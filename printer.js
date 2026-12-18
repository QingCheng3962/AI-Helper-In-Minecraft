'use strict';

/**
 * printer.js — 投影打印（Litematica Printer 的机器人移植，v0.4.3）。
 *
 * Python 侧（aafm_py/litematic.py）负责解析 .litematic、按「加载坐标 + 旋转角」换算，
 * 把绝对坐标方块清单（print 模式，含朝向/半砖等 block state）或选区包围盒
 * （mine/fill/fluid 模式）发给引擎；这里用 mineflayer 自动完成：
 *   - print  打印：按投影放置方块，错误/多余方块（breakExtra）先挖掉
 *   - mine   挖掘：挖掉选区范围内的方块
 *   - fill   填充：用指定方块填满选区
 *   - fluid  排流体：把选区内的水/岩浆源用方块挤掉再挖开
 *
 * 准度（v0.4.3 修正）：
 *   - 参照方块必须「看得见」：从眼睛到点击面的射线不能被别的实心方块挡住；
 *   - 放之前先站稳（停寻路、速度归零、落地）再点，避免服务端位置/距离校验拒绝；
 *   - 每次放置都等服务器确认方块真的变了，变了再验证名字和状态，不对就重试/清掉重放；
 *   - 半砖上下、楼梯上下/朝向、原木轴向等按投影里的 block state 选参照面与视线方向；
 *     点击箱子/木桶等交互方块旁边的位置时自动潜行，防止打开界面；
 *   - 目标格在机器人身体里（或正脚下）时先走到旁边腾位置再放；
 *   - 这一轮没有参照/被挡的方块先放到下一轮（多轮补放），不会直接留洞；
 *   - 打印期间暂停「定时 /lobby」和主动重连，避免机器人被传走。
 *   - 生存模式脚下方块自动补充（footFill / footBlock / footCoord）：
 *     脚下悬空时自动垫一块（优先用配置的脚下方块，找不到就用背包方块），
 *     结束时拆除（投影范围内的不算脚手架，保留）。
 *
 * 行走：创造模式自动飞行；生存模式用 mineflayer-pathfinder 真正寻路走到目标旁
 * （goto(GoalNear)），够不到时（scaffold）再搭方块过去，结束后拆掉；
 * 背包缺材料时自己去「容器区域」配置的容器（箱子/木桶/潜影盒等）打开取出所需方块，
 * 再走回来继续放；找不到材料时弹窗（printerAsk）询问跳过 / 停止。
 */

const { Vec3 } = require('vec3');

const AIR = new Set(['air', 'cave_air', 'void_air', 'structure_void']);
const MAX_REGION_VOLUME = 400000;
const MAX_PRINT_PASSES = 6;

// 可以被方块直接替换掉的方块（水、草、雪层等）
const REPLACEABLE = new Set([
  'air', 'cave_air', 'void_air', 'structure_void', 'water', 'lava', 'bubble_column',
  'grass', 'short_grass', 'tall_grass', 'fern', 'large_fern', 'dead_bush',
  'seagrass', 'tall_seagrass', 'snow', 'vine', 'fire', 'soul_fire', 'light',
  'nether_portal', 'end_portal', 'end_gateway', 'moving_piston', 'piston_head',
  'wheat', 'carrots', 'potatoes', 'beetroots', 'cocoa', 'sweet_berry_bush',
  'kelp', 'kelp_plant', 'hanging_roots', 'glow_lichen', 'sculk_vein',
  'twisting_vines', 'weeping_vines', 'cave_vines', 'cave_vines_plant',
  'pink_petals', 'small_dripleaf', 'frogspawn', 'light_blue_petals'
]);

// 右键会打开界面/触发交互的方块：点它们旁边的面放方块时要先潜行
const INTERACTIVE = new Set([
  'chest', 'trapped_chest', 'barrel', 'ender_chest', 'crafting_table', 'furnace',
  'blast_furnace', 'smoker', 'anvil', 'chipped_anvil', 'damaged_anvil',
  'enchanting_table', 'brewing_stand', 'beacon', 'hopper', 'dropper', 'dispenser',
  'loom', 'cartography_table', 'fletching_table', 'grindstone', 'smithing_table',
  'stonecutter', 'lectern', 'composter', 'cauldron', 'water_cauldron',
  'lava_cauldron', 'powder_snow_cauldron', 'note_block', 'jukebox', 'bell',
  'campfire', 'soul_campfire', 'crafter', 'decorated_pot', 'chiseled_bookshelf',
  'respawn_anchor', 'daylight_detector', 'lever', 'repeater', 'comparator',
  'flower_pot', 'cake'
]);

const FACING_VEC = {
  north: [0, 0, -1], south: [0, 0, 1],
  west: [-1, 0, 0], east: [1, 0, 0],
  up: [0, 1, 0], down: [0, -1, 0]
};
// Minecraft yaw：0=南(+Z)，90=西(-X)，180=北(-Z)，-90=东(+X)
const FACING_YAW = { south: 0, west: 90, north: 180, east: -90 };

const FACE_LIST = [
  { face: new Vec3(0, 1, 0), pri: 0 },   // 点下方方块的顶面（最常见、最稳）
  { face: new Vec3(1, 0, 0), pri: 1 },
  { face: new Vec3(-1, 0, 0), pri: 2 },
  { face: new Vec3(0, 0, 1), pri: 3 },
  { face: new Vec3(0, 0, -1), pri: 4 },
  { face: new Vec3(0, -1, 0), pri: 5 }   // 点上方方块的底面
];

// 方块状态名 → 背包物品名（大多数同名；这些是常见的不一致项）
const ITEM_ALIASES = {
  redstone_wire: 'redstone',
  tripwire: 'string',
  wheat: 'wheat_seeds',
  carrots: 'carrot',
  potatoes: 'potato',
  beetroots: 'beetroot_seeds',
  cocoa: 'cocoa_beans',
  sweet_berry_bush: 'sweet_berries',
  wall_torch: 'torch',
  soul_wall_torch: 'soul_torch',
  redstone_wall_torch: 'redstone_torch',
  water: null,
  lava: null,
  moving_piston: null,
  piston_head: null,
  tall_seagrass: 'seagrass',
  tall_grass: 'short_grass',
  grass: 'short_grass',
  large_fern: 'fern',
  kelp_plant: 'kelp',
  fire: null,
  soul_fire: null,
  bubble_column: null,
  nether_portal: null,
  end_portal: null,
  end_gateway: null,
  light: null,
  structure_void: null,
  frosted_ice: 'ice',
  farmland: 'dirt'
};

function stripNs(name) {
  const s = String(name || '');
  const i = s.indexOf(':');
  return i >= 0 ? s.slice(i + 1) : s;
}

function itemNameForBlock(blockName) {
  const n = stripNs(blockName);
  if (!n) return null;
  if (Object.prototype.hasOwnProperty.call(ITEM_ALIASES, n)) return ITEM_ALIASES[n];
  if (n.startsWith('potted_')) return null;
  if (n.endsWith('_wall_hanging_sign')) return n.replace(/_wall_hanging_sign$/, '_hanging_sign');
  if (n.endsWith('_wall_sign')) return n.replace(/_wall_sign$/, '_sign');
  if (n.endsWith('_wall_banner')) return n.replace(/_wall_banner$/, '_banner');
  if (n.endsWith('_wall_head')) return n.replace(/_wall_head$/, '');
  if (n.endsWith('_wall_skull')) return n.replace(/_wall_skull$/, '');
  if (n === 'wall_torch') return 'torch';
  if (n === 'soul_wall_torch') return 'soul_torch';
  return n;
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, Math.max(0, Number(ms) || 0)));
}

function isAirName(name) {
  return AIR.has(String(name || ''));
}

function isInteractiveName(name) {
  const n = stripNs(name);
  if (!n) return false;
  return INTERACTIVE.has(n)
    || /_shulker_box$/.test(n)
    || /_sign$/.test(n)
    || /_hanging_sign$/.test(n)
    || /_door$/.test(n)
    || /trapdoor$/.test(n)
    || /_button$/.test(n)
    || /_bed$/.test(n)
    || /candle/.test(n);
}

/**
 * 按迭代顺序排序方块清单。
 * @param {Array} items [{x,y,z,...}]
 * @param {string} iteration bottom_up|top_down|left_right|right_left|front_back|back_front|nearest
 * @param {{x:number,y:number,z:number}|null} botPos
 */
function sortItems(items, iteration, botPos) {
  const it = String(iteration || 'bottom_up');
  const list = items.slice();
  const bx = botPos ? botPos.x : 0;
  const by = botPos ? botPos.y : 0;
  const bz = botPos ? botPos.z : 0;
  const keys = {
    bottom_up: (a) => [a.y, a.z, a.x],
    top_down: (a) => [-a.y, a.z, a.x],
    left_right: (a) => [a.x, a.y, a.z],
    right_left: (a) => [-a.x, a.y, a.z],
    front_back: (a) => [a.z, a.y, a.x],
    back_front: (a) => [-a.z, a.y, a.x],
    nearest: (a) => [(a.x - bx) ** 2 + (a.y - by) ** 2 + (a.z - bz) ** 2]
  };
  const fn = keys[it] || keys.bottom_up;
  list.sort((a, b) => {
    const ka = fn(a);
    const kb = fn(b);
    for (let i = 0; i < ka.length; i++) {
      if (ka[i] !== kb[i]) return ka[i] - kb[i];
    }
    return 0;
  });
  return list;
}

function buildRegionItems(region) {
  const r = region || {};
  const min = r.min || {};
  const max = r.max || {};
  let x1 = Math.round(Number(min.x) || 0), y1 = Math.round(Number(min.y) || 0), z1 = Math.round(Number(min.z) || 0);
  let x2 = Math.round(Number(max.x) || 0), y2 = Math.round(Number(max.y) || 0), z2 = Math.round(Number(max.z) || 0);
  if (x1 > x2) { const t = x1; x1 = x2; x2 = t; }
  if (y1 > y2) { const t = y1; y1 = y2; y2 = t; }
  if (z1 > z2) { const t = z1; z1 = z2; z2 = t; }
  const vol = (x2 - x1 + 1) * (y2 - y1 + 1) * (z2 - z1 + 1);
  if (vol <= 0 || vol > MAX_REGION_VOLUME) {
    return { items: [], tooBig: vol > MAX_REGION_VOLUME, volume: vol };
  }
  const items = [];
  for (let y = y1; y <= y2; y++) {
    for (let z = z1; z <= z2; z++) {
      for (let x = x1; x <= x2; x++) items.push({ x, y, z });
    }
  }
  return { items, tooBig: false, volume: vol };
}

// 容器类型匹配（与 features.js 的容器区域保持一致）
function matchContainerType(name, type) {
  const n = String(name || '').toLowerCase();
  if (!n) return false;
  const isChest = (n === 'chest' || n === 'trapped_chest');
  if (type === 'chest') return isChest;
  if (type === 'barrel') return n === 'barrel';
  if (type === 'shulker_box') return /shulker_box$/.test(n);
  if (type === 'ender_chest') return n === 'ender_chest';
  if (type === 'hopper') return n === 'hopper';
  if (type === 'all') {
    return isChest || n === 'barrel' || /shulker_box$/.test(n)
      || n === 'ender_chest' || n === 'hopper' || n === 'dispenser' || n === 'dropper';
  }
  return false;
}

// 把 Python 传来的容器区域 {min:{x,y,z}, max:{x,y,z}, type} 规范化成整数包围盒
function normalizeContainers(region) {
  const r = region || {};
  const a = r.min || {};
  const b = r.max || {};
  const nums = [a.x, a.y, a.z, b.x, b.y, b.z].map((v) => Number(v));
  if (nums.some((v) => !Number.isFinite(v))) return null;
  return {
    min: {
      x: Math.floor(Math.min(nums[0], nums[3])),
      y: Math.floor(Math.min(nums[1], nums[4])),
      z: Math.floor(Math.min(nums[2], nums[5]))
    },
    max: {
      x: Math.floor(Math.max(nums[0], nums[3])),
      y: Math.floor(Math.max(nums[1], nums[4])),
      z: Math.floor(Math.max(nums[2], nums[5]))
    },
    type: String(r.type || 'chest')
  };
}

function normProps(props) {
  if (!props || typeof props !== 'object') return null;
  const out = {};
  const keys = ['facing', 'half', 'type', 'axis', 'hinge', 'part', 'face', 'open', 'rotation', 'attachment', 'hanging'];
  for (const k of keys) {
    if (props[k] == null || props[k] === '') continue;
    let v = props[k];
    if (typeof v === 'boolean') v = v ? 'true' : 'false';
    out[k] = String(v).toLowerCase();
  }
  return Object.keys(out).length ? out : null;
}

class Printer {
  /**
   * @param {object} bot mineflayer bot
   * @param {{log?: Function, emit?: Function, pathfinder?: object}} deps
   *        pathfinder: { pathfinder, goals, Movements }（mineflayer-pathfinder 的导出）
   */
  constructor(bot, deps) {
    this.bot = bot;
    this.log = (deps && deps.log) || ((level, message) => {
      process.stderr.write(`[printer:${level}] ${message}\n`);
    });
    this.emit = (deps && deps.emit) || (() => {});
    this.pathfinder = (deps && deps.pathfinder) || null;
    this.running = false;
    this.stopped = false;
    this.paused = false;
    this._wake = null;
    this._askResolve = null;
    this._scaffold = [];
    this._scaffoldNames = new Map();
    this._targetSet = new Set();
    this._stateLogged = new Set();
    this.stats = null;
    this.mode = 'print';
    this.opts = {};
  }

  // ------------------------------------------------------------------
  // 控制
  // ------------------------------------------------------------------
  /**
   * @param {{mode?: string, blocks?: Array, region?: object, opts?: object}} job
   */
  start(job) {
    if (this.running) {
      return { ok: false, message: '投影打印正在进行中，请先停止。' };
    }
    const j = job || {};
    const opts = j.opts || {};
    const mode = String(j.mode || 'print');
    if (mode === 'print') {
      if (!Array.isArray(j.blocks) || !j.blocks.length) {
        return { ok: false, message: '投影里没有可放置的方块。' };
      }
      if (j.blocks.length > 300000) {
        return { ok: false, message: `投影太大（${j.blocks.length} 块），超出上限 300000 块。` };
      }
    } else {
      const chk = buildRegionItems(j.region);
      if (chk.tooBig) {
        return { ok: false, message: `选区太大（${chk.volume} 格），超出上限 ${MAX_REGION_VOLUME} 格。` };
      }
      if (!chk.items.length) {
        return { ok: false, message: '选区为空，请检查加载坐标与投影尺寸。' };
      }
    }
    this.mode = mode;
    this.opts = opts;
    this.running = true;
    this.stopped = false;
    this.paused = false;
    this._wake = null;
    this._scaffold = [];
    this._scaffoldNames = new Map();
    this._targetSet = new Set();
    this._stateLogged = new Set();
    this._askResolve = null;
    this._ctx = null;
    this.stats = {
      total: 0, processed: 0, placed: 0,
      skipped: 0, missing: 0, failed: 0, startedAt: Date.now()
    };
    this._run(j).catch((e) => {
      const msg = (e && e.stack) ? e.stack : String(e);
      this.log('error', '[投影打印] 出错: ' + msg);
      this._finish(false, '打印出错：' + ((e && e.message) ? e.message : String(e)));
    });
    return { ok: true, message: '开始执行（' + mode + '）。' };
  }

  stop() {
    if (!this.running) return false;
    this.stopped = true;
    this.paused = false;
    this.answer(true);
    this._resume();
    this._haltMovement();
    return true;
  }

  pause() {
    if (!this.running) return false;
    this.paused = true;
    return true;
  }

  resume() {
    if (!this.running) return false;
    this.paused = false;
    this._resume();
    return true;
  }

  /** GUI 弹窗的答复：true=跳过该方块，false=停止打印 */
  answer(skip) {
    if (this._askResolve) {
      const r = this._askResolve;
      this._askResolve = null;
      r(!!skip);
    }
  }

  _resume() {
    try { if (this._wake) this._wake(); } catch (e) { /* ignore */ }
  }

  // ------------------------------------------------------------------
  // 主循环
  // ------------------------------------------------------------------
  async _run(job) {
    const bot = this.bot;
    const opts = this.opts || {};
    const mode = this.mode;
    const intervalMs = Math.max(0, Number(opts.intervalMs) || 0);
    const reach = Math.max(1, Math.min(6, Number(opts.reach) || 4.2));
    const breakExtra = opts.breakExtra !== false;
    const stats = this.stats;
    this._ctx = {
      reach, breakExtra, autoPick: opts.autoPick !== false,
      fillBlock: stripNs(opts.fillBlock || 'stone') || 'stone',
      fetch: opts.fetchFromContainers !== false,
      containers: normalizeContainers(opts.containers),
      footFill: opts.footFill !== false,
      footBlock: stripNs(opts.footBlock || '').trim().toLowerCase(),
      footCoord: String(opts.footCoord || '').trim(),
      ackTimeoutMs: Math.max(400, Number(opts.ackTimeoutMs) || 2500)
    };
    let lastProgressAt = 0;

    const report = (current, force) => {
      const now = Date.now();
      if (!force && now - lastProgressAt < 400) return;
      lastProgressAt = now;
      this.emit({
        event: 'printerProgress', mode,
        done: stats.processed, total: stats.total,
        placed: stats.placed, skipped: stats.skipped,
        missing: stats.missing, failed: stats.failed,
        current: current ? { x: current.x, y: current.y, z: current.z } : null
      });
    };

    let items;
    if (mode === 'print') {
      items = (job.blocks || []).map((b) => ({
        x: Math.round(Number(b.x)), y: Math.round(Number(b.y)), z: Math.round(Number(b.z)),
        name: stripNs(b.name),
        properties: (b.properties && typeof b.properties === 'object') ? b.properties : null
      })).filter((b) => Number.isFinite(b.x) && Number.isFinite(b.y) && Number.isFinite(b.z) && b.name);
      for (const it of items) this._targetSet.add(`${it.x},${it.y},${it.z}`);
    } else {
      const built = buildRegionItems(job.region);
      items = built.items;
    }
    const botPos = bot.entity && bot.entity.position ? bot.entity.position : null;
    items = sortItems(items, opts.iteration, botPos);
    stats.total = items.length;
    report(null, true);

    if (mode === 'print') {
      await this._waitChunks();
      const ent = bot.entity && bot.entity.position;
      const posTxt = ent ? `(${ent.x.toFixed(1)}, ${ent.y.toFixed(1)}, ${ent.z.toFixed(1)})` : '(未知)';
      const jobRegion = job.region || this._regionOf(items);
      const rng = jobRegion && jobRegion.min && jobRegion.max
        ? `｜范围 X ${jobRegion.min.x}..${jobRegion.max.x} Y ${jobRegion.min.y}..${jobRegion.max.y} Z ${jobRegion.min.z}..${jobRegion.max.z}`
        : '';
      this.log('info', `[投影打印] 机器人位置 ${posTxt}，共 ${stats.total} 块${rng}`);
      await this._prepareFootCoord();
    }

    // 多轮补放：暂时没有参照方块 / 被挡住 / 与身体重叠的方块留到下一轮
    let pending = items;
    let pass = 0;
    while (pending.length && !this.stopped) {
      const allowDefer = pass < MAX_PRINT_PASSES - 1;
      const deferred = [];
      for (const item of pending) {
        if (this.stopped) break;
        await this._waitPaused();
        if (this.stopped) break;
        const pos = new Vec3(Math.round(Number(item.x)), Math.round(Number(item.y)), Math.round(Number(item.z)));
        if (!this._ctx) break;
        if (this._ctx.footFill && !this._creative()) {
          try { await this._ensureFootSupport(); } catch (e) { /* ignore */ }
          if (this.stopped) break;
        }
        let res = 'done';
        try {
          if (mode === 'print') res = await this._handlePrint(pos, item.name, item.properties, allowDefer, pass);
          else if (mode === 'mine') await this._handleMine(pos);
          else if (mode === 'fill') await this._handleFill(pos, this._ctx.fillBlock);
          else if (mode === 'fluid') await this._handleFluid(pos, this._ctx.fillBlock);
        } catch (e) {
          stats.failed += 1;
          this.log('error', `[投影打印] 处理 (${pos.x}, ${pos.y}, ${pos.z}) 出错: ` + ((e && e.message) || e));
          res = 'done';
        }
        if (res === 'defer') {
          deferred.push(item);
          continue;
        }
        stats.processed += 1;
        report({ x: pos.x, y: pos.y, z: pos.z });
        if (intervalMs > 0 && !this.stopped) await sleep(intervalMs);
      }
      if (this.stopped) break;
      pending = deferred;
      if (pending.length) {
        pass += 1;
        this.log('info', `[投影打印] 第 ${pass} 轮补放：还有 ${pending.length} 块等待相邻方块/被遮挡`);
        await sleep(150);
      }
    }

    // 收尾：拆掉生存模式搭的脚手架
    try { await this._cleanupScaffold(); } catch (e) { /* ignore */ }
    this._finish(true, '');
  }

  _regionOf(items) {
    if (!items || !items.length) return null;
    let minX = Infinity, minY = Infinity, minZ = Infinity;
    let maxX = -Infinity, maxY = -Infinity, maxZ = -Infinity;
    for (const it of items) {
      if (it.x < minX) minX = it.x;
      if (it.y < minY) minY = it.y;
      if (it.z < minZ) minZ = it.z;
      if (it.x > maxX) maxX = it.x;
      if (it.y > maxY) maxY = it.y;
      if (it.z > maxZ) maxZ = it.z;
    }
    if (!Number.isFinite(minX)) return null;
    return { min: { x: minX, y: minY, z: minZ }, max: { x: maxX, y: maxY, z: maxZ } };
  }

  async _waitChunks() {
    const bot = this.bot;
    try {
      if (typeof bot.waitForChunksToLoad === 'function') {
        await Promise.race([bot.waitForChunksToLoad(), sleep(8000)]);
      }
    } catch (e) { /* ignore */ }
  }

  async _waitPaused() {
    while (this.paused && !this.stopped) {
      await new Promise((resolve) => {
        let t = null;
        const done = () => { if (t) clearTimeout(t); resolve(); };
        this._wake = done;
        t = setTimeout(done, 300);
      });
      this._wake = null;
    }
  }

  _creative() {
    const m = String((this.opts || {}).creativeMode || 'auto');
    if (m === 'creative') return true;
    if (m === 'survival') return false;
    try { return !!(this.bot.game && this.bot.game.gameMode === 'creative'); } catch (e) { return false; }
  }

  _finish(finishedNormally, message) {
    const stats = this.stats || { total: 0, processed: 0, placed: 0, skipped: 0, missing: 0, failed: 0 };
    const stopped = this.stopped && finishedNormally;
    const mode = this.mode || 'print';
    const verb = { print: '放置', mine: '挖掘', fill: '填充', fluid: '排流体' }[mode] || '完成';
    let msg = message;
    if (!msg) {
      const parts = [`共 ${stats.total} 格`, `${verb} ${stats.placed}`];
      if (stats.skipped) parts.push(`跳过 ${stats.skipped}`);
      if (stats.missing) parts.push(`缺材料 ${stats.missing}`);
      if (stats.failed) parts.push(`失败 ${stats.failed}`);
      msg = (stopped ? '已停止：' : '完成：') + parts.join('，');
    }
    this.log('info', '[投影打印] ' + msg);
    this.emit({
      event: 'printerResult',
      ok: finishedNormally && !stopped,
      stopped: !!stopped,
      mode,
      done: stats.processed, total: stats.total,
      placed: stats.placed, skipped: stats.skipped,
      missing: stats.missing, failed: stats.failed,
      message: msg
    });
    this.running = false;
    this.paused = false;
    this.stopped = false;
    this._ctx = null;
    this._askResolve = null;
    this._haltMovement();
  }

  /** 停掉寻路并关掉可能还开着的容器界面。 */
  _haltMovement() {
    const bot = this.bot;
    try {
      if (bot && bot.pathfinder && typeof bot.pathfinder.stop === 'function') bot.pathfinder.stop();
    } catch (e) { /* ignore */ }
    try {
      if (bot && typeof bot.clearControlStates === 'function') bot.clearControlStates();
    } catch (e) { /* ignore */ }
    try {
      if (bot && bot.currentWindow && typeof bot.closeWindow === 'function') {
        bot.closeWindow(bot.currentWindow).catch(() => {});
      }
    } catch (e) { /* ignore */ }
  }

  // ------------------------------------------------------------------
  // 方块状态 / 匹配 / 可替换判断
  // ------------------------------------------------------------------
  _propsOf(block) {
    if (!block) return {};
    try {
      if (typeof block.getProperties === 'function') {
        const p = block.getProperties();
        if (p && typeof p === 'object') return p;
      }
    } catch (e) { /* ignore */ }
    if (block._properties && typeof block._properties === 'object') return block._properties;
    return {};
  }

  _isReplaceable(block) {
    if (!block || !block.name) return true;
    if (isAirName(block.name)) return true;
    if (REPLACEABLE.has(block.name)) return true;
    if (block.liquid) return true;
    return false;
  }

  _isInteractive(block) {
    return !!block && isInteractiveName(block.name);
  }

  /**
   * 目标格里的方块是否已经（按投影）正确：名字相同，且能控制的朝向/半砖/轴向一致。
   */
  _matches(block, name, props) {
    if (!block || block.name !== stripNs(name)) return false;
    const p = normProps(props);
    if (!p) return true;
    const actual = this._propsOf(block);
    const n = stripNs(name);
    if (/_slab$/.test(n) && p.type != null && actual.type != null && String(actual.type) !== p.type) {
      return false;
    }
    if (/(_stairs$|trapdoor$|_door$)/.test(n) && p.half != null && actual.half != null
        && String(actual.half) !== p.half) {
      return false;
    }
    if (/(_log|_wood|_stem|_hyphae|_pillar|basalt|hay_block|bone_block)$/.test(n)
        && p.axis != null && actual.axis != null && String(actual.axis) !== p.axis) {
      return false;
    }
    if (/_stairs$/.test(n) && p.facing != null && actual.facing != null
        && String(actual.facing) !== p.facing) {
      return false;
    }
    return true;
  }

  /**
   * 按投影的 block state 决定可用的点击面。
   * 返回 [[dx,dy,dz], ...] 或 null（不限制）。
   */
  _facesFor(name, props) {
    const n = stripNs(name || '');
    const p = normProps(props) || {};
    const has = (k) => p[k] != null && p[k] !== '';
    if (/_slab$/.test(n) && has('type')) {
      // 上半砖：点上方方块的底面，或点侧面偏上；下半砖：点下方方块顶面，或点侧面偏下
      if (p.type === 'top') return [[0, -1, 0], [1, 0, 0], [-1, 0, 0], [0, 0, 1], [0, 0, -1]];
      if (p.type === 'bottom' || p.type === 'double') return [[0, 1, 0], [1, 0, 0], [-1, 0, 0], [0, 0, 1], [0, 0, -1]];
    }
    if (/_stairs$/.test(n) && has('half')) {
      if (p.half === 'top') return [[0, -1, 0], [1, 0, 0], [-1, 0, 0], [0, 0, 1], [0, 0, -1]];
      if (p.half === 'bottom') return [[0, 1, 0], [1, 0, 0], [-1, 0, 0], [0, 0, 1], [0, 0, -1]];
    }
    if (/trapdoor$/.test(n) && has('half')) {
      if (p.half === 'top') return [[0, -1, 0], [1, 0, 0], [-1, 0, 0], [0, 0, 1], [0, 0, -1]];
      if (p.half === 'bottom') return [[0, 1, 0], [1, 0, 0], [-1, 0, 0], [0, 0, 1], [0, 0, -1]];
    }
    if (has('axis') && /(_log|_wood|_stem|_hyphae|_pillar|basalt|hay_block|bone_block)$/.test(n)) {
      if (p.axis === 'x') return [[1, 0, 0], [-1, 0, 0]];
      if (p.axis === 'y') return [[0, 1, 0], [0, -1, 0]];
      if (p.axis === 'z') return [[0, 0, 1], [0, 0, -1]];
    }
    if (/(wall_torch|soul_wall_torch|redstone_wall_torch)$/.test(n) && has('facing')) {
      const v = FACING_VEC[p.facing];
      if (v) return [[v[0], v[1], v[2]]];
    }
    if (/^(torch|soul_torch|redstone_torch|redstone_wire|repeater|comparator)$/.test(n)) {
      return [[0, 1, 0]];
    }
    if (/_pressure_plate$/.test(n) || /_rail$/.test(n) || n === 'powered_rail'
        || n === 'detector_rail' || n === 'activator_rail' || /_carpet$/.test(n)) {
      return [[0, 1, 0]];
    }
    if ((/_button$/.test(n) || n === 'lever') && has('face')) {
      if (p.face === 'floor') return [[0, 1, 0]];
      if (p.face === 'ceiling') return [[0, -1, 0]];
      // wall：具体朝向由点击的水平面决定，放开候选面重试
      return null;
    }
    return null;
  }

  /** 需要控制的「上半/下半」：半砖 type / 楼梯·活板门 half；否则 null */
  _neededHalf(name, props) {
    const n = stripNs(name || '');
    const p = normProps(props) || {};
    if (/_slab$/.test(n) && p.type) {
      if (p.type === 'top') return 'top';
      if (p.type === 'bottom' || p.type === 'double') return 'bottom';
    }
    if (/(_stairs$|trapdoor$)/.test(n) && p.half) {
      return p.half === 'top' ? 'top' : 'bottom';
    }
    return null;
  }

  // ------------------------------------------------------------------
  // 各模式处理
  // ------------------------------------------------------------------
  /**
   * 打印单个方块。返回 'done' 或 'defer'（这一轮没有可用的参照/被挡住，留到下一轮补放）。
   */
  async _handlePrint(pos, name, properties, allowDefer = false, pass = 0) {
    const bot = this.bot;
    const stats = this.stats;
    const want = stripNs(name);
    const props = normProps(properties);
    let cur = bot.blockAt(pos);
    if (this._matches(cur, want, props)) {
      stats.skipped += 1;
      return 'done';
    }
    if (!want || !itemNameForBlock(want)) {
      stats.skipped += 1;
      return 'done';
    }
    // 目标格在机器人身体里 / 正脚下：先走到旁边腾位置
    if (this._isBodyBlocked(pos)) {
      await this._avoidBody(pos);
    }
    if (!(await this._reachTarget(pos))) {
      await this._fail(pos, want, '够不到该位置');
      return 'done';
    }
    await this._settle();
    cur = bot.blockAt(pos);
    if (this._matches(cur, want, props)) {
      stats.skipped += 1;
      return 'done';
    }
    // 第一轮先快速判断有没有可用的参照方块：没有就留到下一轮（可能是相邻方块还没放/被挡住）
    if (allowDefer && pass === 0 && !this._findReferences(pos, want, props).length) {
      return 'defer';
    }
    // 目标格被非可替换方块占着：先挖掉
    if (cur && !this._isReplaceable(cur)) {
      if (!this._ctx.breakExtra) {
        await this._fail(pos, want, '目标位置被 ' + cur.name + ' 占着（未开启挖掉多余方块）');
        return 'done';
      }
      const okDig = await this._digAt(pos);
      if (!okDig) {
        await this._fail(pos, want, '挖掉多余方块失败（' + cur.name + '）');
        return 'done';
      }
    }
    let res = await this._placeAt(pos, want, props);
    if (res.ok) {
      const fin = bot.blockAt(pos);
      if (this._matches(fin, want, props)) {
        stats.placed += 1;
      } else if (fin && fin.name === want) {
        // 位置与方块对了，只是朝向等状态没完全对上：算放上，记一次日志
        stats.placed += 1;
        const k = `${pos.x},${pos.y},${pos.z}`;
        if (!this._stateLogged.has(k)) {
          this._stateLogged.add(k);
          this.log('info', `[投影打印] (${pos.x}, ${pos.y}, ${pos.z}) 的 ${want} 朝向/状态与投影略有不同（位置已放准）`);
        }
      } else {
        await this._fail(pos, want, '放置后方块不匹配（当前 ' + (fin ? fin.name : '?') + '）');
        return 'done';
      }
      return 'done';
    }
    if (res.missing) {
      await this._placeMissing(pos, want, props);
      return 'done';
    }
    if (res.noRef && allowDefer) {
      return 'defer';
    }
    // 目标格里出现了错误的方块 / 放置异常：清掉再试一次
    const b2 = bot.blockAt(pos);
    if (b2 && !this._isReplaceable(b2) && b2.name !== want && this._ctx.breakExtra) {
      await this._digAt(pos);
    }
    res = await this._placeAt(pos, want, props);
    if (res.ok) {
      const fin = bot.blockAt(pos);
      if (fin && fin.name === want) {
        stats.placed += 1;
        return 'done';
      }
    }
    if (res.missing) {
      await this._placeMissing(pos, want, props);
      return 'done';
    }
    await this._fail(pos, want, res.reason || '放置失败');
    return 'done';
  }

  async _handleMine(pos) {
    const bot = this.bot;
    const stats = this.stats;
    const b = bot.blockAt(pos);
    if (!b || isAirName(b.name)) {
      stats.skipped += 1;
      return;
    }
    if (b.name === 'water' || b.name === 'lava') {
      stats.skipped += 1;
      return;
    }
    if (b.diggable === false) {
      stats.skipped += 1;
      return;
    }
    if (this._isBodyBlocked(pos)) await this._avoidBody(pos);
    if (!(await this._reachTarget(pos))) {
      await this._fail(pos, b.name, '够不到该位置');
      return;
    }
    await this._settle();
    const b2 = bot.blockAt(pos);
    if (!b2 || isAirName(b2.name)) {
      stats.skipped += 1;
      return;
    }
    if (b2.diggable === false) {
      stats.skipped += 1;
      return;
    }
    const ok = await this._digAt(pos);
    if (ok) stats.placed += 1;
    else await this._fail(pos, b2.name, '挖掘失败');
  }

  async _handleFill(pos, fillName) {
    const bot = this.bot;
    const stats = this.stats;
    const cur = bot.blockAt(pos);
    if (cur && cur.name === fillName) {
      stats.skipped += 1;
      return;
    }
    if (this._isBodyBlocked(pos)) await this._avoidBody(pos);
    if (!(await this._reachTarget(pos))) {
      await this._fail(pos, fillName, '够不到该位置');
      return;
    }
    await this._settle();
    const b2 = bot.blockAt(pos);
    if (b2 && b2.name === fillName) {
      stats.skipped += 1;
      return;
    }
    if (b2 && !this._isReplaceable(b2)) {
      if (!this._ctx.breakExtra) {
        await this._fail(pos, fillName, '目标位置被 ' + b2.name + ' 占着');
        return;
      }
      const okDig = await this._digAt(pos);
      if (!okDig) {
        await this._fail(pos, fillName, '挖掉 ' + b2.name + ' 失败');
        return;
      }
    }
    const res = await this._placeAt(pos, fillName, null);
    if (res.ok) {
      stats.placed += 1;
    } else if (res.missing) {
      await this._placeMissing(pos, fillName, null);
    } else {
      await this._fail(pos, fillName, res.reason || '填充失败');
    }
  }

  async _handleFluid(pos, blockName) {
    const bot = this.bot;
    const stats = this.stats;
    const b = bot.blockAt(pos);
    if (!b) return;
    const isLiquid = b.name === 'water' || b.name === 'lava' || b.liquid === true;
    if (!isLiquid) {
      stats.skipped += 1;
      return;
    }
    if (this._isBodyBlocked(pos)) await this._avoidBody(pos);
    if (!(await this._reachTarget(pos))) {
      await this._fail(pos, b.name, '够不到该位置');
      return;
    }
    await this._settle();
    const b2 = bot.blockAt(pos);
    const stillLiquid = b2 && (b2.name === 'water' || b2.name === 'lava' || b2.liquid === true);
    if (!stillLiquid) {
      stats.skipped += 1;
      return;
    }
    // 先用一个实心方块把流体挤掉，再把它挖开 → 留下空气
    const fillName = blockName || 'stone';
    let res = await this._placeAt(pos, fillName, null);
    let missReason = '';
    if (!res.ok && res.missing) {
      // 缺挤流体的方块：也去容器里拿
      const f = await this._fetchMaterial(fillName, 1);
      missReason = f.reason || '';
      if (f.got > 0 && !this.stopped && await this._reachTarget(pos)) {
        await this._settle();
        res = await this._placeAt(pos, fillName, null);
        if (!res.ok && res.missing) missReason = res.reason || missReason;
      }
    }
    if (!res.ok) {
      if (res.missing) {
        stats.missing += 1;
        this.log('warn', `[投影打印] (${pos.x}, ${pos.y}, ${pos.z}) 排流体缺 ${fillName}: ${missReason}`);
        await this._askSkipOrStop(pos, b2.name, missReason || ('背包里没有 ' + blockName));
      } else {
        await this._fail(pos, b2.name, res.reason || '排流体失败');
      }
      return;
    }
    await sleep(150);
    const placedBlock = bot.blockAt(pos);
    if (placedBlock && !isAirName(placedBlock.name) && placedBlock.name !== 'water' && placedBlock.name !== 'lava') {
      try { await this._digAt(pos); } catch (e) { /* ignore */ }
    }
    stats.placed += 1;
  }

  async _fail(pos, name, reason) {
    this.stats.failed += 1;
    this.log('warn', `[投影打印] (${pos.x}, ${pos.y}, ${pos.z}) ${name} 失败：${reason}`);
    await this._askSkipOrStop(pos, name, reason);
  }

  /** 弹窗问是否跳过当前方块（askOnError=false 时不弹窗，直接继续）。 */
  async _askSkipOrStop(pos, name, reason) {
    if (!this._ctx || this.opts.askOnError === false) return;
    if (this.stopped) return;
    const skip = await this._askSkip(pos, name, reason);
    if (!skip) this.stopped = true;
  }

  /**
   * 背包里没有要放的方块：去「容器区域」找容器取材料，再走回目标位置重新放置；
   * 取不到就记为缺材料并弹窗询问跳过 / 停止。
   */
  async _placeMissing(pos, name, properties) {
    const stats = this.stats;
    const r = await this._fetchMaterial(name, 1);
    if (r.got > 0 && !this.stopped) {
      if (await this._reachTarget(pos)) {
        await this._settle();
        const cur = this.bot.blockAt(pos);
        if (this._matches(cur, name, properties)) {
          stats.skipped += 1;
          return;
        }
        const res = await this._placeAt(pos, name, properties);
        if (res.ok) {
          stats.placed += 1;
          return;
        }
        if (!res.missing) {
          await this._fail(pos, name, res.reason || '放置失败');
          return;
        }
      } else {
        await this._fail(pos, name, '取到材料后仍够不到目标位置');
        return;
      }
    }
    stats.missing += 1;
    const msg = r.reason || ('背包里没有 ' + name);
    this.log('warn', `[投影打印] (${pos.x}, ${pos.y}, ${pos.z}) ${name} 缺材料：${msg}`);
    await this._askSkipOrStop(pos, name, msg);
  }

  // ------------------------------------------------------------------
  // 容器取材料：按「容器区域」的包围盒与类型找容器 → 走过去 → 打开取出所需方块
  // ------------------------------------------------------------------
  _countItem(itemName) {
    const want = stripNs(itemName);
    let n = 0;
    let items = [];
    try { items = this.bot.inventory ? this.bot.inventory.items() : []; } catch (e) { items = []; }
    for (const it of items) {
      if (it && stripNs(it.name) === want) n += Number(it.count) || 0;
    }
    return n;
  }

  _scanContainers() {
    const reg = this._ctx && this._ctx.containers;
    if (!reg) return [];
    const bot = this.bot;
    const { min, max } = reg;
    const vol = (max.x - min.x + 1) * (max.y - min.y + 1) * (max.z - min.z + 1);
    if (vol <= 0 || vol > MAX_REGION_VOLUME) {
      this.log('warn', `[投影打印] 容器区域太大（${vol} 格），请缩小「容器区域」的起止坐标。`);
      return [];
    }
    const out = [];
    for (let y = min.y; y <= max.y; y++) {
      for (let z = min.z; z <= max.z; z++) {
        for (let x = min.x; x <= max.x; x++) {
          let b = null;
          try { b = bot.blockAt(new Vec3(x, y, z)); } catch (e) { b = null; }
          if (!b || !b.name) continue;
          if (!matchContainerType(b.name, reg.type)) continue;
          out.push({ x, y, z, block: b });
        }
      }
    }
    return out;
  }

  /** 寻路走到某个方块旁（容器用）。 */
  async _gotoBlock(entry) {
    const reach = (this._ctx && this._ctx.reach) || 4.2;
    const target = new Vec3(entry.x, entry.y, entry.z);
    if (this._inReach(target, reach)) return true;
    return this._walkNear(target, reach);
  }

  async _withdrawFrom(entry, itemName, need) {
    const bot = this.bot;
    let win = null;
    let got = 0;
    try {
      win = await bot.openContainer(entry.block);
    } catch (e) {
      this.log('warn', `[投影打印] 打开容器失败 (${entry.x}, ${entry.y}, ${entry.z}): ${(e && e.message) || e}`);
      return 0;
    }
    try {
      await sleep(250);
      const invStart = Number(win.inventoryStart) || Math.max(0, win.slots.length - 36);
      for (let i = 0; i < invStart; i++) {
        if (this.stopped) break;
        if (this._countItem(itemName) >= need) break;
        const it = win.slots[i];
        if (!it || !it.name) continue;
        if (stripNs(it.name) !== itemName) continue;
        const cnt = Number(it.count) || 1;
        try {
          await bot.clickWindow(i, 0, 1); // shift 点击：整组拿进背包
          got += cnt;
        } catch (e) { /* ignore */ }
        await sleep(90);
      }
    } finally {
      try { if (win) await bot.closeWindow(win); } catch (e) { /* ignore */ }
    }
    if (got) {
      this.log('info', `[投影打印] 从容器 (${entry.x}, ${entry.y}, ${entry.z}) 取出 ${got} 个 ${itemName}`);
    }
    return got;
  }

  /**
   * 去容器取需要的方块。返回 { ok, got, reason }。
   * @param {string} blockName 方块名（或物品名）
   * @param {number} needCount 需要至少拿到多少个
   */
  async _fetchMaterial(blockName, needCount) {
    const want = itemNameForBlock(blockName);
    const need = Math.max(1, Number(needCount) || 1);
    if (!want) return { ok: false, got: 0, reason: `方块 ${blockName} 没有对应物品` };
    if (this._countItem(want) >= need) return { ok: true, got: 0, reason: '' };
    if (!this._ctx || !this._ctx.fetch) {
      return { ok: false, got: 0, reason: `未开启「去容器取材料」（背包里没有 ${blockName}）` };
    }
    const reg = this._ctx.containers;
    if (!reg) {
      return { ok: false, got: 0, reason: `未配置容器区域（背包里没有 ${blockName}）` };
    }
    if (typeof this.bot.inventory.emptySlotCount === 'function'
        && this.bot.inventory.emptySlotCount() <= 0) {
      return { ok: false, got: 0, reason: `背包已满，无法从容器取出 ${blockName}` };
    }
    const list = this._scanContainers();
    if (!list.length) {
      return { ok: false, got: 0, reason: `容器区域里没找到 ${reg.type} 类型的容器（缺少 ${blockName}）` };
    }
    const me = this.bot.entity && this.bot.entity.position;
    if (me) {
      list.sort((a, b) => Math.hypot(a.x - me.x, a.y - me.y, a.z - me.z)
        - Math.hypot(b.x - me.x, b.y - me.y, b.z - me.z));
    }
    let got = 0;
    for (const entry of list) {
      if (this.stopped) break;
      if (this._countItem(want) >= need) break;
      const near = await this._gotoBlock(entry);
      if (!near) {
        this.log('warn', `[投影打印] 够不到容器 (${entry.x}, ${entry.y}, ${entry.z})，换下一个`);
        continue;
      }
      got += await this._withdrawFrom(entry, want, need);
    }
    if (this._countItem(want) >= need) return { ok: true, got, reason: '' };
    return { ok: false, got, reason: `背包和容器里都没有 ${blockName}（需要 ${want}）` };
  }

  _askSkip(pos, name, reason) {
    return new Promise((resolve) => {
      let done = false;
      let timer = null;
      const finish = (val) => {
        if (done) return;
        done = true;
        if (timer) clearTimeout(timer);
        this._askResolve = null;
        resolve(!!val);
      };
      this._askResolve = finish;
      // 先挂超时计时器再发事件：同步 reply/answer 时也能把计时器清掉
      timer = setTimeout(() => finish(true), 90000);
      this.emit({
        event: 'printerAsk',
        x: pos.x, y: pos.y, z: pos.z,
        name: String(name || ''),
        mode: this.mode,
        reason: String(reason || '')
      });
      // 90 秒没人回答就默认跳过，别卡死打印
    });
  }

  // ------------------------------------------------------------------
  // 到达 / 飞行 / 寻路 / 脚手架
  // ------------------------------------------------------------------
  _eyePos() {
    const bot = this.bot;
    if (!bot || !bot.entity || !bot.entity.position) return null;
    const e = bot.entity;
    const eyeH = Math.min(1.62, Number(e.height) || 1.62);
    return e.position.offset(0, eyeH, 0);
  }

  _inReach(target, reach) {
    const eye = this._eyePos();
    if (!eye) return false;
    const center = new Vec3(target.x + 0.5, target.y + 0.5, target.z + 0.5);
    return eye.distanceTo(center) <= (reach || 4.2);
  }

  _atRest() {
    const bot = this.bot;
    const e = bot && bot.entity;
    if (!e) return true;
    try {
      if (bot.pathfinder && typeof bot.pathfinder.isMoving === 'function' && bot.pathfinder.isMoving()) {
        return false;
      }
    } catch (err) { /* ignore */ }
    if (e.onGround === false) {
      const v = e.velocity;
      if (v && (Math.abs(v.x || 0) + Math.abs(v.y || 0) + Math.abs(v.z || 0)) > 0.12) return false;
      return false; // 还在空中/下落
    }
    const v = e.velocity;
    if (v) {
      if (Math.abs(v.x || 0) + Math.abs(v.z || 0) > 0.06) return false;
    }
    return true;
  }

  /** 等机器人站稳（停控制、速度归零、落地），再让位置包发出去。 */
  async _settle() {
    const bot = this.bot;
    const e = bot && bot.entity;
    if (!e || !e.position) return;
    try { if (typeof bot.clearControlStates === 'function') bot.clearControlStates(); } catch (err) { /* ignore */ }
    for (let i = 0; i < 14; i++) {
      if (this.stopped) break;
      if (this._atRest()) break;
      await sleep(50);
    }
    await sleep(35);
  }

  /** 目标格是不是机器人身体占着的格子（脚、头、或正脚下站着的方块）。 */
  _isBodyBlocked(pos) {
    const e = this.bot && this.bot.entity;
    if (!e || !e.position) return false;
    const f = e.position.floored();
    if (f.x === pos.x && f.z === pos.z && (pos.y === f.y || pos.y === f.y + 1)) return true;
    const below = f.offset(0, -1, 0);
    if (below.x === pos.x && below.y === pos.y && below.z === pos.z) return true;
    return false;
  }

  /** 目标格在机器人身体里/正脚下时，走到旁边 2 格的空位。 */
  async _avoidBody(pos) {
    if (!this._isBodyBlocked(pos)) return false;
    const bot = this.bot;
    if (this._creative()) {
      try {
        if (bot.creative) await bot.creative.flyTo(new Vec3(pos.x + 2.5, pos.y + 1.5, pos.z + 0.5));
      } catch (e) { /* ignore */ }
      await this._settle();
      return !this._isBodyBlocked(pos);
    }
    const spots = [];
    for (const [dx, dz] of [[2, 0], [-2, 0], [0, 2], [0, -2], [1, 0], [-1, 0], [0, 1], [0, -1],
                            [2, 2], [-2, -2], [2, -2], [-2, 2]]) {
      spots.push(new Vec3(pos.x + dx, pos.y, pos.z + dz));
    }
    for (const s of spots) {
      if (this.stopped) return false;
      let free = true;
      for (const dy of [0, 1]) {
        const b = bot.blockAt(new Vec3(s.x, s.y + dy, s.z));
        if (b && b.name && !isAirName(b.name) && !this._isReplaceable(b)) { free = false; break; }
      }
      if (!free) continue;
      const moved = await this._gotoSpot(s, 3000);
      if (moved && !this._isBodyBlocked(pos)) {
        await this._settle();
        return true;
      }
    }
    try {
      if (typeof bot.setControlState === 'function') {
        bot.setControlState('back', true);
        await sleep(450);
        bot.setControlState('back', false);
      }
    } catch (e) { /* ignore */ }
    await this._settle();
    return !this._isBodyBlocked(pos);
  }

  _movements() {
    const bot = this.bot;
    const pack = this.pathfinder;
    const movements = new pack.Movements(bot);
    movements.canDig = false; // 不挖别人的建筑，绕路走
    try { movements.allowFreeMotion = false; } catch (e) { /* ignore */ }
    return movements;
  }

  /** 用 pathfinder 走到指定坐标/方块旁：返回 'arrived' | 'error' | 'timeout'。 */
  async _runGoto(goal, timeoutMs) {
    const bot = this.bot;
    const pf = bot && bot.pathfinder;
    if (!pf) return 'error';
    let timer = null;
    const timeout = new Promise((resolve) => {
      timer = setTimeout(() => resolve('timeout'), timeoutMs);
    });
    let outcome = 'error';
    try {
      const run = (typeof pf.goto === 'function')
        ? pf.goto(goal).then(() => 'arrived').catch(() => 'error')
        : (() => {
            try { pf.setGoal(goal); } catch (e) { return Promise.resolve('error'); }
            return this._waitGoalFallback(timeoutMs);
          })();
      outcome = await Promise.race([run, timeout]);
    } finally {
      if (timer) clearTimeout(timer);
      try { if (typeof pf.stop === 'function') pf.stop(); } catch (e) { /* ignore */ }
    }
    return outcome;
  }

  async _waitGoalFallback(timeoutMs) {
    const deadline = Date.now() + timeoutMs;
    const pf = this.bot && this.bot.pathfinder;
    while (Date.now() < deadline && !this.stopped) {
      if (this.paused) { await sleep(150); continue; }
      if (pf && typeof pf.isMoving === 'function' && !pf.isMoving()) return 'arrived';
      await sleep(120);
    }
    return 'timeout';
  }

  /** 走到某个格子（脚站在该格）并尽量精确到位。 */
  async _gotoSpot(spot, timeoutMs = 4000) {
    const bot = this.bot;
    const pack = this.pathfinder;
    const pf = bot && bot.pathfinder;
    if (!pf || !pack || !pack.goals || !pack.Movements) return false;
    try { pf.setMovements(this._movements()); } catch (e) { return false; }
    const goal = new pack.goals.GoalNear(spot.x, spot.y, spot.z, 0);
    const outcome = await this._runGoto(goal, timeoutMs);
    const ent = bot.entity;
    if (!ent || !ent.position) return false;
    const d = Math.hypot(ent.position.x - (spot.x + 0.5), ent.position.z - (spot.z + 0.5));
    return outcome === 'arrived' || d <= 1.5;
  }

  async _reachTarget(target) {
    const reach = (this._ctx && this._ctx.reach) || 4.2;
    if (this.stopped) return false;
    if (this._inReach(target, reach) && this._atRest()) return true;
    await this._settle();
    if (this._inReach(target, reach)) return true;
    if (this._creative()) {
      if (await this._creativeGoto(target, reach)) {
        await this._settle();
        if (this._inReach(target, reach)) return true;
      }
    }
    // 用 mineflayer-pathfinder 真正寻路走到目标方块旁
    if (await this._walkNear(target, reach)) return this._inReach(target, reach);
    if (this.opts.scaffold !== false) {
      const canScaffold = this._creative() || this._scaffoldItem() != null;
      if (canScaffold) {
        const ok = await this._scaffoldToward(target, reach);
        await this._settle();
        return ok || this._inReach(target, reach);
      }
    }
    return false;
  }

  async _creativeGoto(target, reach) {
    const bot = this.bot;
    try { bot.creative.startFlying(); } catch (e) { /* ignore */ }
    const cands = [
      [1.5, 1.5, 0], [-1.5, 1.5, 0], [0, 1.5, 1.5], [0, 1.5, -1.5],
      [1.5, 1.5, 1.5], [-1.5, 1.5, -1.5], [1.5, 1.5, -1.5], [-1.5, 1.5, 1.5]
    ];
    const center = new Vec3(target.x + 0.5, target.y + 0.5, target.z + 0.5);
    for (const off of cands) {
      const dest = new Vec3(target.x + 0.5 + off[0], target.y + 0.5 + off[1], target.z + 0.5 + off[2]);
      if (dest.distanceTo(center) > reach - 0.4) continue;
      let b = null;
      try { b = bot.blockAt(dest); } catch (e) { b = null; }
      if (b && !isAirName(b.name)) continue;
      try { await bot.creative.flyTo(dest); } catch (e) { continue; }
      await sleep(160);
      if (this._inReach(target, reach)) return true;
    }
    try { await bot.creative.flyTo(new Vec3(target.x + 0.5, target.y + 2.4, target.z + 0.5)); } catch (e) { /* ignore */ }
    await sleep(160);
    return this._inReach(target, reach);
  }

  /**
   * 用 mineflayer-pathfinder 真正寻路走到目标方块旁。
   * 优先用 pathfinder.goto(goal)（到达/失败都会结束），没有 goto 时退回 setGoal + 轮询；
   * 超时或没路径时返回 false，交给搭方块脚手架。
   */
  async _walkNear(target, reach) {
    const bot = this.bot;
    const pack = this.pathfinder;
    const pf = bot && bot.pathfinder;
    if (!pf || !pack || !pack.goals || !pack.Movements) return false;
    const range = Math.max(1, Math.floor((Number(reach) || 4.2) - 2.2));
    try { pf.setMovements(this._movements()); } catch (e) { return false; }
    const goal = new pack.goals.GoalNear(target.x, target.y, target.z, range);
    const ent = bot.entity;
    const dist = ent && ent.position ? ent.position.distanceTo(target) : 10;
    const timeoutMs = Math.max(5000, Math.min(25000, 4000 + dist * 800));
    const outcome = await this._runGoto(goal, timeoutMs);
    const ok = this._inReach(target, reach);
    if (!ok) {
      this.log('info', `[投影打印] 寻路到 (${target.x}, ${target.y}, ${target.z}) 未到达（${outcome}）`);
    } else {
      await this._settle();
    }
    return ok;
  }

  _scaffoldItem() {
    const pref = stripNs((this.opts || {}).scaffoldBlock || '').trim().toLowerCase();
    return this._pickBlockItem(pref);
  }

  _pickBlockItem(pref) {
    const bot = this.bot;
    let items = [];
    try { items = bot.inventory ? bot.inventory.items() : []; } catch (e) { items = []; }
    const blocksByName = (bot.registry && bot.registry.blocksByName) || {};
    const registryEmpty = Object.keys(blocksByName).length === 0; // mock / 未加载注册表时不做限制
    const cands = items.filter((it) => {
      const n = stripNs(it && it.name);
      if (!n) return false;
      if (n.endsWith('_shulker_box')) return false;
      if (registryEmpty) return true;
      const def = blocksByName[n];
      if (!def) return false;
      if (def.boundingBox === 'empty') return false; // 火把、草、水等不能当垫脚/搭路
      return true;
    });
    if (!cands.length) return null;
    if (pref) {
      const hit = cands.find((it) => stripNs(it.name) === pref);
      if (hit) return hit;
    }
    // 优先选数量多的那一组
    cands.sort((a, b) => Number(b.count) - Number(a.count));
    return cands[0];
  }

  _scaffoldNameFor(item) {
    return stripNs(item && item.name);
  }

  _recordScaffold(pos, name) {
    const k = `${pos.x},${pos.y},${pos.z}`;
    if (!this._scaffold.some((s) => s.x === pos.x && s.y === pos.y && s.z === pos.z)) {
      this._scaffold.push({ x: pos.x, y: pos.y, z: pos.z });
    }
    if (name) this._scaffoldNames.set(k, stripNs(name));
  }

  async _pillarUp() {
    const bot = this.bot;
    const item = this._scaffoldItem();
    if (!item) return false;
    try {
      if (!(bot.heldItem && bot.heldItem.name === item.name && bot.heldItem.slot === item.slot)) {
        await bot.equip(item, 'hand');
      }
    } catch (e) { return false; }
    const ent = bot.entity;
    const belowPos = ent.position.offset(0, -1, 0).floored();
    const below = bot.blockAt(belowPos);
    if (!below || isAirName(below.name)) return false;
    const y0 = ent.position.y;
    try {
      bot.setControlState('jump', true);
      await sleep(180);
      const p = bot.lookAt(below.position.offset(0.5, 1.0, 0.5), true);
      if (p && typeof p.catch === 'function') await p.catch(() => {});
      await bot.placeBlock(below, new Vec3(0, 1, 0));
    } catch (e) {
      try { bot.setControlState('jump', false); } catch (_) { /* ignore */ }
      return false;
    }
    try { bot.setControlState('jump', false); } catch (e) { /* ignore */ }
    await sleep(400);
    if (bot.entity.position.y > y0 + 0.5) {
      this._recordScaffold({ x: below.position.x, y: below.position.y + 1, z: below.position.z },
        this._scaffoldNameFor(item));
      return true;
    }
    return false;
  }

  async _bridgeStep(dx, dz) {
    const bot = this.bot;
    const item = this._scaffoldItem();
    if (!item) return false;
    try {
      if (!(bot.heldItem && bot.heldItem.name === item.name && bot.heldItem.slot === item.slot)) {
        await bot.equip(item, 'hand');
      }
    } catch (e) { return false; }
    const ent = bot.entity;
    const pos = ent.position;
    let sx = 0, sz = 0;
    if (Math.abs(dx) >= Math.abs(dz)) sx = dx > 0 ? 1 : -1;
    else sz = dz > 0 ? 1 : -1;
    const dest = new Vec3(Math.floor(pos.x) + sx, Math.floor(pos.y) - 1, Math.floor(pos.z) + sz);
    const cur = bot.blockAt(dest);
    if (!cur || isAirName(cur.name)) {
      const refs = this._findReferences(dest, this._scaffoldNameFor(item), null);
      if (!refs.length) return false;
      const r = await this._placeWithRef(refs[0], dest);
      if (!r.ok) return false;
      this._recordScaffold({ x: dest.x, y: dest.y, z: dest.z }, this._scaffoldNameFor(item));
    }
    try {
      const p = bot.lookAt(dest.offset(0.5, 1.6, 0.5), true);
      if (p && typeof p.catch === 'function') await p.catch(() => {});
      bot.setControlState('forward', true);
      await sleep(420);
      bot.setControlState('forward', false);
    } catch (e) {
      try { bot.setControlState('forward', false); } catch (_) { /* ignore */ }
    }
    await sleep(220);
    return true;
  }

  async _scaffoldToward(target, reach) {
    const bot = this.bot;
    if (!this._creative() && this._scaffoldItem() == null) return this._inReach(target, reach);
    for (let i = 0; i < 16 && !this.stopped; i++) {
      if (this._inReach(target, reach)) return true;
      if (!bot.entity || !bot.entity.position) return false;
      const p = bot.entity.position;
      const dy = target.y - p.y;
      let ok = false;
      if (dy > 1.0) ok = await this._pillarUp();
      else ok = await this._bridgeStep(target.x + 0.5 - p.x, target.z + 0.5 - p.z);
      if (!ok) return this._inReach(target, reach);
      await sleep(200);
    }
    return this._inReach(target, reach);
  }

  async _cleanupScaffold() {
    if (!this._scaffold.length) return;
    const bot = this.bot;
    const list = this._scaffold.slice().reverse();
    let removed = 0;
    let left = 0;
    for (const s of list) {
      if (this.stopped) break;
      const k = `${s.x},${s.y},${s.z}`;
      if (this._targetSet && this._targetSet.size && this._targetSet.has(k)) continue; // 投影范围内的方块保留
      const pos = new Vec3(s.x, s.y, s.z);
      let b = null;
      try { b = bot.blockAt(pos); } catch (e) { b = null; }
      if (!b || isAirName(b.name)) continue;
      const wantName = this._scaffoldNames.get(k);
      if (wantName && b.name !== wantName) continue; // 已经被换成别的方块，不拆
      if (!this._inReach(pos, 5.0)) {
        if (this._creative()) {
          try { await this._creativeGoto(pos, 5.0); } catch (e) { /* ignore */ }
        } else {
          try { await this._walkNear(pos, 5.0); } catch (e) { /* ignore */ }
        }
      }
      if (!this._creative() && !this._inReach(pos, 5.5)) {
        left += 1;
        continue;
      }
      try {
        await this._digAt(pos);
        removed += 1;
      } catch (e) {
        left += 1;
      }
      await sleep(80);
    }
    this._scaffold = [];
    this._scaffoldNames = new Map();
    if (removed || left) {
      this.log('info', `[投影打印] 脚手架已拆除 ${removed} 块` + (left ? `，${left} 块够不到未拆` : ''));
    }
  }

  // ------------------------------------------------------------------
  // 脚下方块自动补充（footFill / footBlock / footCoord）
  // ------------------------------------------------------------------
  async _prepareFootCoord() {
    const ctx = this._ctx || {};
    const raw = String(ctx.footCoord || '').trim();
    if (!raw || this._creative() || this.stopped) return;
    const nums = raw.split(/[\s,，;；]+/).map((v) => Number(v)).filter((v) => Number.isFinite(v));
    if (nums.length < 3) {
      this.log('warn', `[投影打印] 脚下补充坐标格式不对（应为 x,y,z）：${raw}`);
      return;
    }
    const target = new Vec3(Math.floor(nums[0]), Math.floor(nums[1]), Math.floor(nums[2]));
    const ent = this.bot.entity;
    const startCell = ent && ent.position ? ent.position.floored() : null;
    const far = !startCell || startCell.distanceTo(target) > 1.5;
    if (far) {
      const reached = await this._gotoSpot(target, 20000);
      if (!reached) {
        this.log('warn', `[投影打印] 走不到脚下补充坐标 (${target.x}, ${target.y}, ${target.z})，继续按当前位置打印`);
        return;
      }
      await this._settle();
    }
    const cell = target.offset(0, -1, 0);
    const ok = await this._placeSupportAt(cell);
    if (ok) {
      this.log('info', `[投影打印] 已走到脚下补充坐标 (${target.x}, ${target.y}, ${target.z}) 并在正下方垫好方块`);
    } else {
      this.log('warn', `[投影打印] 脚下补充坐标 (${target.x}, ${target.y}, ${target.z}) 下方已有方块或没有可垫的材料`);
    }
  }

  async _ensureFootSupport() {
    const bot = this.bot;
    const ctx = this._ctx || {};
    if (!ctx.footFill || this.stopped) return;
    if (this._creative()) return;
    const ent = bot.entity;
    if (!ent || !ent.position) return;
    if (ent.onGround === false) return; // 正在下落：等落地再看
    const feet = ent.position.floored();
    const below = feet.offset(0, -1, 0);
    let b = null;
    try { b = bot.blockAt(below); } catch (e) { b = null; }
    if (b && b.liquid) return;
    if (b && !this._isReplaceable(b) && b.boundingBox !== 'empty') return; // 已有支撑
    const ok = await this._placeSupportAt(below, true);
    if (ok) {
      this.log('info', `[投影打印] 脚下悬空，已自动补充支撑方块 (${below.x}, ${below.y}, ${below.z})`);
    }
  }

  async _placeSupportAt(cell, quiet = false) {
    const bot = this.bot;
    if (this.stopped) return false;
    const cur = bot.blockAt(cell);
    if (cur && !cur.liquid && !this._isReplaceable(cur) && cur.boundingBox !== 'empty') return true;
    if (cur && cur.liquid) { if (!quiet) return false; }
    const ctx = this._ctx || {};
    const pref = String(ctx.footBlock || '').trim() || stripNs((this.opts || {}).scaffoldBlock || '').trim().toLowerCase();
    let item = this._pickBlockItem(pref);
    if (!item && ctx.fetch && ctx.containers && pref) {
      // 配置了指定脚下方块且开了容器取料：去容器拿一点
      const f = await this._fetchMaterial(pref, 1);
      if (f.got > 0) item = this._pickBlockItem(pref);
    }
    if (!item) {
      if (!quiet) this.log('warn', `[投影打印] 脚下 (${cell.x}, ${cell.y}, ${cell.z}) 需要垫方块，但背包里没有可用的方块`);
      return false;
    }
    const name = this._scaffoldNameFor(item);
    try {
      if (!(bot.heldItem && stripNs(bot.heldItem.name) === name && bot.heldItem.slot === item.slot)) {
        if (typeof bot.equip === 'function') await bot.equip(item, 'hand');
      }
    } catch (e) { return false; }
    const refs = this._findReferences(cell, name, null);
    for (const ref of refs.slice(0, 5)) {
      if (this.stopped) break;
      await this._placeWithRef(ref, cell);
      const now = bot.blockAt(cell);
      if (now && !isAirName(now.name) && !this._isReplaceable(now) && now.boundingBox !== 'empty') {
        this._recordScaffold({ x: cell.x, y: cell.y, z: cell.z }, name);
        return true;
      }
    }
    return false;
  }

  // ------------------------------------------------------------------
  // 参照方块 / 视线检测
  // ------------------------------------------------------------------
  /**
   * 从眼睛到点击面中心的射线是否没被别的实心方块挡住。
   * 途经参照方块本身（或中途碰到的都不是实心方块）视为可见。
   */
  _hasLineOfSight(refPos, point) {
    const bot = this.bot;
    const eye = this._eyePos();
    if (!eye) return true;
    const dx = point.x - eye.x, dy = point.y - eye.y, dz = point.z - eye.z;
    const dist = Math.hypot(dx, dy, dz);
    if (dist < 1e-4) return true;
    const steps = Math.max(3, Math.ceil(dist / 0.04));
    for (let i = 1; i < steps; i++) {
      const t = i / steps;
      const px = Math.floor(eye.x + dx * t);
      const py = Math.floor(eye.y + dy * t);
      const pz = Math.floor(eye.z + dz * t);
      if (px === refPos.x && py === refPos.y && pz === refPos.z) return true;
      let b = null;
      try { b = bot.blockAt(new Vec3(px, py, pz)); } catch (e) { b = null; }
      if (!b || !b.name) continue;         // 区块未加载：不当作遮挡
      if (isAirName(b.name)) continue;
      if (b.liquid) continue;
      if (b.boundingBox === 'empty') continue; // 草、火把等不挡视线
      if (this._isReplaceable(b)) continue;
      return false;
    }
    return true;
  }

  /**
   * 找出所有可用的「参照方块 + 点击面 + 点击位置」，按（状态匹配度, 优先级）排序。
   * 元素：{ block, face, delta, point, pri, penalty, dest }
   */
  _findReferences(pos, name, props) {
    const bot = this.bot;
    const n = stripNs(name || '');
    const p = normProps(props);
    const facesAllowed = this._facesFor(n, p);
    const neededHalf = this._neededHalf(n, p);
    const eye = this._eyePos();
    const wantYaw = (/_stairs$/.test(n) && p && p.facing != null && FACING_YAW[p.facing] !== undefined)
      ? FACING_YAW[p.facing] : null;
    const out = [];
    for (const fdef of FACE_LIST) {
      const f = fdef.face;
      if (facesAllowed) {
        const okFace = facesAllowed.some((a) => a[0] === f.x && a[1] === f.y && a[2] === f.z);
        if (!okFace) continue;
      }
      if (neededHalf && f.y === 1 && neededHalf === 'top') continue;
      if (neededHalf && f.y === -1 && neededHalf === 'bottom') continue;
      const rp = pos.offset(-f.x, -f.y, -f.z);
      let rb = null;
      try { rb = bot.blockAt(rp); } catch (e) { rb = null; }
      if (!rb || !rb.name) continue;
      if (isAirName(rb.name)) continue;
      if (rb.liquid) continue;
      if (rb.boundingBox === 'empty') continue;
      if (this._isReplaceable(rb)) continue;
      const rn = stripNs(rb.name);
      if (rn === 'water' || rn === 'lava') continue;
      // 点击位置（相对参照方块的 0..1 坐标）：
      // 侧面点上半/下半决定半砖/楼梯的 half；上下两面本身就决定了 half
      let cy;
      if (f.y === 1) cy = 1.0;
      else if (f.y === -1) cy = 0.0;
      else cy = (neededHalf === 'top') ? 0.75 : (neededHalf === 'bottom') ? 0.25 : 0.5;
      const delta = { x: 0.5 + f.x * 0.5, y: cy, z: 0.5 + f.z * 0.5 };
      const point = new Vec3(rp.x + delta.x, rp.y + delta.y, rp.z + delta.z);
      if (!this._hasLineOfSight(rp, point)) continue;
      let penalty = 0;
      if (wantYaw !== null && eye) {
        // 楼梯朝向 = 放置瞬间玩家的水平朝向：尽量让视线方向落在投影要求的朝向附近
        const yaw = Math.atan2(-(point.x - eye.x), (point.z - eye.z)) * 180 / Math.PI;
        const diff = Math.abs(((yaw - wantYaw) % 360 + 540) % 360 - 180);
        penalty = diff <= 42 ? 0 : 1 + (diff - 42) / 90;
      }
      out.push({
        block: rb, face: f, delta, point, pri: fdef.pri, penalty, dest: pos
      });
    }
    out.sort((a, b) => (a.penalty - b.penalty) || (a.pri - b.pri));
    return out;
  }

  /** 兼容旧接口：返回一个参照方块（{block, face}）。 */
  _findReference(pos) {
    const refs = this._findReferences(pos, '', null);
    return refs.length ? refs[0] : null;
  }

  /** 当前位置找不到参照时，换到目标周围其他位置再试。 */
  async _repositionForPlacement(pos) {
    const bot = this.bot;
    if (!bot || !bot.entity || !bot.entity.position) return false;
    if (this._creative()) return false;
    if (!bot.pathfinder || !this.pathfinder) return false;
    const reach = (this._ctx && this._ctx.reach) || 4.2;
    const cands = [
      [2, 0], [-2, 0], [0, 2], [0, -2],
      [1, 0], [-1, 0], [0, 1], [0, -1],
      [2, 2], [-2, 2], [2, -2], [-2, -2]
    ];
    for (const [dx, dz] of cands) {
      if (this.stopped) return false;
      if (Math.hypot(dx, dz) > reach - 1.2) continue;
      const cx = pos.x + dx, cy = pos.y, cz = pos.z + dz;
      const s1 = bot.blockAt(new Vec3(cx, cy, cz));
      const s2 = bot.blockAt(new Vec3(cx, cy + 1, cz));
      if (s1 && s1.name && !isAirName(s1.name) && !this._isReplaceable(s1)) continue;
      if (s2 && s2.name && !isAirName(s2.name) && !this._isReplaceable(s2)) continue;
      const moved = await this._gotoSpot(new Vec3(cx, cy, cz), 1800);
      if (moved && this._inReach(pos, reach)) {
        await this._settle();
        return true;
      }
    }
    return false;
  }

  // ------------------------------------------------------------------
  // 方块放置：选参照面 → 看准 → 潜行（交互方块）→ 发放置包 → 等确认 → 验证
  // ------------------------------------------------------------------
  /**
   * 朝参照方块的某个面点一下（放方块），并等服务器把目标格更新过来。
   * @param {{block: object, face: Vec3, delta?: object, dest?: Vec3}} ref
   * @param {Vec3} pos 期望放置的目标格
   */
  async _placeWithRef(ref, pos) {
    const bot = this.bot;
    const block = ref.block;
    const face = ref.face;
    if (!block || !block.position || !face) return { ok: false, reason: '参照方块无效' };
    const dest = block.position.plus(face);
    if (pos && (dest.x !== pos.x || dest.y !== pos.y || dest.z !== pos.z)) {
      return { ok: false, reason: '参照面计算错误' };
    }
    const delta = ref.delta || { x: 0.5 + face.x * 0.5, y: 0.5 + face.y * 0.5, z: 0.5 + face.z * 0.5 };
    const point = new Vec3(block.position.x + delta.x, block.position.y + delta.y, block.position.z + delta.z);
    const before = bot.blockAt(dest);
    const beforeName = before ? before.name : '';
    const beforeType = before && typeof before.type === 'number' ? before.type : null;
    const sneaking = this._isInteractive(block) && typeof bot.setControlState === 'function';
    const ackMs = (this._ctx && this._ctx.ackTimeoutMs) || 2500;
    try {
      if (sneaking) bot.setControlState('sneak', true);
      if (typeof bot.lookAt === 'function') {
        const lp = bot.lookAt(point, true);
        if (lp && typeof lp.catch === 'function') await lp.catch(() => {});
      }
      await sleep(40);
      if (typeof bot._genericPlace === 'function') {
        await bot._genericPlace(block, face, { delta, forceLook: 'ignore', swingArm: 'right' });
      } else if (typeof bot.placeBlock === 'function') {
        // 兼容测试 mock / 较老的 mineflayer
        await bot.placeBlock(block, face);
      } else {
        return { ok: false, reason: '当前 bot 不支持放置方块' };
      }
      const deadline = Date.now() + ackMs;
      while (!this.stopped && Date.now() < deadline) {
        const now = bot.blockAt(dest);
        const nowName = now ? now.name : '';
        const nowType = now && typeof now.type === 'number' ? now.type : null;
        if (beforeType !== null && nowType !== null) {
          if (nowType !== beforeType) return { ok: true };
        } else if (nowName !== beforeName) {
          return { ok: true };
        }
        await sleep(35);
      }
      if (this.stopped) return { ok: false, reason: '已停止' };
      return { ok: false, reason: '服务器没有确认放置（可能距离过远/被拒绝）', timeout: true };
    } catch (e) {
      const now = bot.blockAt(dest);
      const nowName = now ? now.name : '';
      const nowType = now && typeof now.type === 'number' ? now.type : null;
      const changed = (beforeType !== null && nowType !== null)
        ? nowType !== beforeType : nowName !== beforeName;
      if (changed) return { ok: true };
      return { ok: false, reason: '放置失败: ' + ((e && e.message) || e), threw: true };
    } finally {
      if (sneaking) {
        try { bot.setControlState('sneak', false); } catch (e) { /* ignore */ }
      }
    }
  }

  /** 双台阶：在已放的底层半砖上再点一下合并成双层。 */
  async _completeDoubleSlab(pos, want, props) {
    const bot = this.bot;
    const b = bot.blockAt(pos);
    if (!b) return false;
    try {
      if (typeof bot.lookAt === 'function') {
        const lp = bot.lookAt(b.position.offset(0.5, 0.98, 0.5), true);
        if (lp && typeof lp.catch === 'function') await lp.catch(() => {});
      }
      await sleep(40);
      if (typeof bot._genericPlace === 'function') {
        await bot._genericPlace(b, new Vec3(0, 1, 0), { forceLook: 'ignore', swingArm: 'right' });
      } else if (typeof bot.placeBlock === 'function') {
        await bot.placeBlock(b, new Vec3(0, 1, 0));
      }
    } catch (e) { /* ignore */ }
    const deadline = Date.now() + 1200;
    while (Date.now() < deadline && !this.stopped) {
      if (this._matches(bot.blockAt(pos), want, props)) return true;
      await sleep(40);
    }
    return this._matches(bot.blockAt(pos), want, props);
  }

  /**
   * 准备手持物品：创造模式调出方块（不用消耗材料），生存模式从背包找。
   * 返回 { ok, missing?, reason? }
   */
  async _holdItemFor(name) {
    const bot = this.bot;
    const want = stripNs(name);
    if (this._creative()) {
      if (!(await this._creativeHoldBlock(want))) {
        return { ok: false, reason: '创造模式无法调出方块 ' + want };
      }
      return { ok: true };
    }
    const item = this._findItemFor(want, (this._ctx && this._ctx.autoPick) !== false);
    if (!item) return { ok: false, missing: true, reason: '背包里没有 ' + want };
    try {
      const cur = bot.heldItem;
      if (!(cur && stripNs(cur.name) === stripNs(item.name) && cur.slot === item.slot)) {
        await bot.equip(item, 'hand');
      }
      // mock 的 equip 只设置 heldItem；真实 mineflayer 会同步 quickBarSlot
      if (typeof bot.setQuickBarSlot === 'function' && item.slot != null) {
        // 若 equip 后 heldItem 仍不一致，再切一次快捷栏
        const h = bot.heldItem;
        if (!(h && stripNs(h.name) === stripNs(item.name))) {
          const bar = Number(item.slot) - 36;
          if (bar >= 0 && bar <= 8) bot.setQuickBarSlot(bar);
        }
      }
    } catch (e) {
      return { ok: false, reason: '切换手持物品失败' };
    }
    return { ok: true };
  }

  /**
   * 在目标格放方块（选参照面 / 重试 / 状态校验）。
   * 返回 { ok: true } | { ok:false, missing:true } | { ok:false, noRef?:true, reason }
   */
  async _placeAt(pos, name, properties) {
    const bot = this.bot;
    const want = stripNs(name);
    const props = normProps(properties);
    const ctx = this._ctx || {};
    const reach = ctx.reach || 4.2;
    const hold = await this._holdItemFor(want);
    if (!hold.ok) return hold;

    let lastReason = '';
    let stateTries = 0;
    for (let attempt = 0; attempt < 3 && !this.stopped; attempt++) {
      if (!this._inReach(pos, reach) || !this._atRest()) {
        if (!(await this._reachTarget(pos))) {
          return { ok: false, reason: '够不到该位置' };
        }
        await this._settle();
      }
      if (this._isBodyBlocked(pos)) {
        await this._avoidBody(pos);
      }
      // 确认一下手持物品（切过容器/自动吃/其它插件可能改过）
      if (!this._creative()) {
        const held = bot.heldItem;
        const wantItem = itemNameForBlock(want);
        if (!(held && stripNs(held.name) === wantItem)) {
          const h2 = await this._holdItemFor(want);
          if (!h2.ok) return h2;
        }
      }
      const refs = this._findReferences(pos, want, props);
      if (!refs.length) {
        if (attempt === 0 && (this.opts || {}).autoReposition !== false && !this._creative()) {
          const moved = await this._repositionForPlacement(pos);
          if (moved) continue;
        }
        return { ok: false, noRef: true, reason: '没有可依附的参照方块' };
      }
      let retryThisAttempt = false;
      for (const ref of refs) {
        if (this.stopped) break;
        const pre = bot.blockAt(pos);
        if (this._matches(pre, want, props)) return { ok: true };
        const r = await this._placeWithRef(ref, pos);
        const after = bot.blockAt(pos);
        if (this._matches(after, want, props)) return { ok: true };
        if (after && after.name === want) {
          // 方块名对了，但朝向/半砖等状态不一致
          if (/_slab$/.test(want) && props && props.type === 'double') {
            if (await this._completeDoubleSlab(pos, want, props)) return { ok: true };
          }
          if (stateTries === 0) {
            stateTries += 1;
            lastReason = '方块朝向/状态与投影不一致';
            await this._digAt(pos);
            retryThisAttempt = true;
            break;
          }
          // 再试一次仍不同：位置和方块都是对的，接受
          return { ok: true, stateWrong: true };
        }
        if (r && r.ok) {
          // 放置确认到了目标格，但目标格里的方块又不对（被替换/被别的方块占了）
          const cur = bot.blockAt(pos);
          if (cur && !this._isReplaceable(cur) && cur.name !== want && ctx.breakExtra !== false) {
            await this._digAt(pos);
          }
          lastReason = '放置位置异常';
        } else {
          lastReason = (r && r.reason) || lastReason || '放置失败';
          if (r && r.threw) await this._settle();
        }
      }
      if (retryThisAttempt) continue;
      await this._settle();
    }
    return { ok: false, reason: lastReason || '放置失败' };
  }

  async _creativeHoldBlock(name) {
    const bot = this.bot;
    const itemName = itemNameForBlock(name);
    if (!itemName) return false;
    try {
      const byName = bot.registry && bot.registry.itemsByName;
      const def = byName ? byName[itemName] : null;
      if (!def) return false;
      const Item = require('prismarine-item')(bot.registry);
      await bot.creative.setInventorySlot(36, new Item(def.id, 1));
      try { bot.setQuickBarSlot(0); } catch (e) { /* ignore */ }
      return true;
    } catch (e) {
      return false;
    }
  }

  /**
   * 挖掉目标格里的方块并等它真的变成空气/可替换方块。
   * 返回是否已挖掉。
   */
  async _digAt(pos) {
    const bot = this.bot;
    for (let attempt = 0; attempt < 3 && !this.stopped; attempt++) {
      const b = bot.blockAt(pos);
      if (!b || isAirName(b.name) || this._isReplaceable(b)) return true;
      try {
        if (typeof bot.lookAt === 'function') {
          const lp = bot.lookAt(b.position.offset(0.5, 0.5, 0.5), true);
          if (lp && typeof lp.catch === 'function') await lp.catch(() => {});
        }
        if (typeof bot.canDigBlock === 'function' && !bot.canDigBlock(b)) return false;
        await bot.dig(b, true);
      } catch (e) {
        const now = bot.blockAt(pos);
        if (!now || isAirName(now.name) || this._isReplaceable(now)) return true;
      }
      const deadline = Date.now() + 1500;
      while (Date.now() < deadline && !this.stopped) {
        const now = bot.blockAt(pos);
        if (!now || isAirName(now.name) || this._isReplaceable(now)) return true;
        await sleep(40);
      }
      await this._settle();
    }
    const fin = bot.blockAt(pos);
    return !!(fin && (isAirName(fin.name) || this._isReplaceable(fin)));
  }

  async _digBlock(block) {
    if (!block || !block.position) return false;
    return this._digAt(block.position);
  }

  _findItemFor(blockName, autoPick) {
    const want = itemNameForBlock(blockName);
    if (!want) return null;
    const bot = this.bot;
    const held = bot.heldItem;
    if (!autoPick) {
      return (held && stripNs(held.name) === want) ? held : null;
    }
    if (held && stripNs(held.name) === want) return held;
    let items = [];
    try { items = bot.inventory ? bot.inventory.items() : []; } catch (e) { items = []; }
    return items.find((it) => it && stripNs(it.name) === want) || null;
  }
}

module.exports = {
  Printer, itemNameForBlock, stripNs, sortItems, buildRegionItems, isAirName,
  matchContainerType, normalizeContainers, normProps, isInteractiveName
};
