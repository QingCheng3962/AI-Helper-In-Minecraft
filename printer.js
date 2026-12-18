'use strict';

/**
 * printer.js — 投影打印（Litematica Printer 的机器人移植，v0.4.3）。
 *
 * Python 侧（aafm_py/litematic.py）负责解析 .litematic、按「加载坐标 + 旋转角」换算，
 * 把绝对坐标方块清单（print 模式）或选区包围盒（mine/fill/fluid 模式）发给引擎；
 * 这里用 mineflayer 自动完成：
 *   - print  打印：按投影放置方块，错误/多余方块（breakExtra）先挖掉
 *   - mine   挖掘：挖掉选区范围内的方块
 *   - fill   填充：用指定方块填满选区
 *   - fluid  排流体：把选区内的水/岩浆源用方块挤掉再挖开
 *
 * 创造模式：自动起飞、飞到方块旁、直接调出方块放置（不用材料、不用走路）；
 * 生存模式：
 *   - 行走：用 mineflayer-pathfinder 真正寻路走到目标方块旁（goal_reached / 超时处理），
 *     够不到时（scaffold）再搭方块过去，结束后把搭的方块拆掉；
 *   - 材料：背包里缺某个方块时，自己去「容器区域」里配置的容器（箱子/木桶/潜影盒等）
 *     打开容器把所需方块取进背包，再走回目标位置继续放；找不到材料时弹窗询问是否跳过。
 * 遇到错误方块（askOnError）：发 printerAsk 事件到 GUI 弹窗，等 printerAnswer 决定是否跳过。
 */

const { Vec3 } = require('vec3');

const AIR = new Set(['air', 'cave_air', 'void_air', 'structure_void']);
const MAX_REGION_VOLUME = 400000;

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
  water: null,
  lava: null,
  moving_piston: null,
  piston_head: null,
  tall_seagrass: 'seagrass',
  tall_grass: 'short_grass',
  large_fern: 'fern',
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
    this._askResolve = null;
    this.stats = {
      total: 0, processed: 0, placed: 0,
      skipped: 0, missing: 0, failed: 0, startedAt: Date.now()
    };
    this._run(j).catch((e) => {
      const msg = (e && e.message) ? e.message : String(e);
      this.log('error', '[投影打印] 出错: ' + msg);
      this._finish(false, '打印出错：' + msg);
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
      containers: normalizeContainers(opts.containers)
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
        name: stripNs(b.name)
      })).filter((b) => Number.isFinite(b.x) && Number.isFinite(b.y) && Number.isFinite(b.z) && b.name);
    } else {
      const built = buildRegionItems(job.region);
      items = built.items;
    }
    const botPos = bot.entity && bot.entity.position ? bot.entity.position : null;
    items = sortItems(items, opts.iteration, botPos);
    stats.total = items.length;
    report(null, true);

    for (const item of items) {
      if (this.stopped) break;
      await this._waitPaused();
      if (this.stopped) break;

      const pos = new Vec3(Math.round(Number(item.x)), Math.round(Number(item.y)), Math.round(Number(item.z)));
      if (!this._ctx) break;
      try {
        if (mode === 'print') await this._handlePrint(pos, item.name);
        else if (mode === 'mine') await this._handleMine(pos);
        else if (mode === 'fill') await this._handleFill(pos, this._ctx.fillBlock);
        else if (mode === 'fluid') await this._handleFluid(pos, this._ctx.fillBlock);
      } catch (e) {
        stats.failed += 1;
      }
      stats.processed += 1;
      report({ x: pos.x, y: pos.y, z: pos.z });
      if (intervalMs > 0 && !this.stopped) await sleep(intervalMs);
    }

    // 收尾：拆掉生存模式搭的脚手架
    try { await this._cleanupScaffold(); } catch (e) { /* ignore */ }
    this._finish(true, '');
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
      if (bot && bot.currentWindow && typeof bot.closeWindow === 'function') {
        bot.closeWindow(bot.currentWindow).catch(() => {});
      }
    } catch (e) { /* ignore */ }
  }

  // ------------------------------------------------------------------
  // 各模式处理
  // ------------------------------------------------------------------
  async _handlePrint(pos, name) {
    const bot = this.bot;
    const stats = this.stats;
    const cur = bot.blockAt(pos);
    if (cur && cur.name === name) {
      stats.skipped += 1;
      return;
    }
    if (!name || !itemNameForBlock(name)) {
      stats.skipped += 1;
      return;
    }
    if (!(await this._reachTarget(pos))) {
      await this._fail(pos, name, '够不到该位置');
      return;
    }
    const nowBlock = bot.blockAt(pos);
    if (nowBlock && nowBlock.name === name) {
      stats.skipped += 1;
      return;
    }
    if (nowBlock && !isAirName(nowBlock.name)) {
      if (!this._ctx.breakExtra) {
        await this._fail(pos, name, '目标位置被 ' + nowBlock.name + ' 占着（未开启挖掉多余方块）');
        return;
      }
      const okDig = await this._digBlock(nowBlock);
      if (!okDig) {
        await this._fail(pos, name, '挖掉多余方块失败（' + nowBlock.name + '）');
        return;
      }
    }
    const res = await this._placeAt(pos, name);
    if (res.ok) {
      stats.placed += 1;
    } else if (res.missing) {
      await this._placeMissing(pos, name);
    } else {
      await this._fail(pos, name, res.reason || '放置失败');
    }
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
    if (!(await this._reachTarget(pos))) {
      await this._fail(pos, b.name, '够不到该位置');
      return;
    }
    const b2 = bot.blockAt(pos);
    if (!b2 || isAirName(b2.name)) {
      stats.skipped += 1;
      return;
    }
    if (b2.diggable === false) {
      stats.skipped += 1;
      return;
    }
    const ok = await this._digBlock(b2);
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
    if (!(await this._reachTarget(pos))) {
      await this._fail(pos, fillName, '够不到该位置');
      return;
    }
    const b2 = bot.blockAt(pos);
    if (b2 && b2.name === fillName) {
      stats.skipped += 1;
      return;
    }
    if (b2 && !isAirName(b2.name)) {
      if (b2.name === 'water' || b2.name === 'lava') {
        // 液体：用方块挤掉，不需要先挖
      } else if (!this._ctx.breakExtra) {
        await this._fail(pos, fillName, '目标位置被 ' + b2.name + ' 占着');
        return;
      } else {
        const okDig = await this._digBlock(b2);
        if (!okDig) {
          await this._fail(pos, fillName, '挖掉 ' + b2.name + ' 失败');
          return;
        }
      }
    }
    const res = await this._placeAt(pos, fillName);
    if (res.ok) {
      stats.placed += 1;
    } else if (res.missing) {
      await this._placeMissing(pos, fillName);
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
    if (!(await this._reachTarget(pos))) {
      await this._fail(pos, b.name, '够不到该位置');
      return;
    }
    const b2 = bot.blockAt(pos);
    const stillLiquid = b2 && (b2.name === 'water' || b2.name === 'lava' || b2.liquid === true);
    if (!stillLiquid) {
      stats.skipped += 1;
      return;
    }
    // 先用一个实心方块把流体挤掉，再把它挖开 → 留下空气
    const fillName = blockName || 'stone';
    let res = await this._placeAt(pos, fillName);
    let missReason = '';
    if (!res.ok && res.missing) {
      // 缺挤流体的方块：也去容器里拿
      const f = await this._fetchMaterial(fillName, 1);
      missReason = f.reason || '';
      if (f.got > 0 && !this.stopped && await this._reachTarget(pos)) {
        res = await this._placeAt(pos, fillName);
        if (!res.ok && res.missing) missReason = res.reason || missReason;
      }
    }
    if (!res.ok) {
      if (res.missing) {
        stats.missing += 1;
        await this._askSkipOrStop(pos, b2.name, missReason || ('背包里没有 ' + blockName));
      } else {
        await this._fail(pos, b2.name, res.reason || '排流体失败');
      }
      return;
    }
    await sleep(150);
    const placedBlock = bot.blockAt(pos);
    if (placedBlock && !isAirName(placedBlock.name) && placedBlock.name !== 'water' && placedBlock.name !== 'lava') {
      try { await bot.dig(placedBlock, true); } catch (e) { /* ignore */ }
    }
    stats.placed += 1;
  }

  async _fail(pos, name, reason) {
    this.stats.failed += 1;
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
  async _placeMissing(pos, name) {
    const stats = this.stats;
    const r = await this._fetchMaterial(name, 1);
    if (r.got > 0 && !this.stopped) {
      if (await this._reachTarget(pos)) {
        const cur = this.bot.blockAt(pos);
        if (cur && cur.name === name) {
          stats.skipped += 1;
          return;
        }
        const res = await this._placeAt(pos, name);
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
    await this._askSkipOrStop(pos, name, r.reason || ('背包里没有 ' + name));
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
    const reach = this._ctx ? this._ctx.reach : 4.2;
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
  _inReach(target, reach) {
    const bot = this.bot;
    if (!bot || !bot.entity || !bot.entity.position) return false;
    const eye = bot.entity.position.offset(0, Math.min(1.62, Number(bot.entity.height) || 1.62), 0);
    const center = new Vec3(target.x + 0.5, target.y + 0.5, target.z + 0.5);
    return eye.distanceTo(center) <= (reach || 4.2);
  }

  async _reachTarget(target) {
    const reach = this._ctx ? this._ctx.reach : 4.2;
    if (this.stopped) return false;
    if (this._inReach(target, reach)) return true;
    if (this._creative()) {
      if (await this._creativeGoto(target, reach)) return true;
    }
    // 用 mineflayer-pathfinder 真正寻路走到目标方块旁
    if (await this._walkNear(target, reach)) return true;
    if (this.opts.scaffold !== false) {
      return this._scaffoldToward(target, reach);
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
    try {
      const movements = new pack.Movements(bot);
      movements.canDig = false; // 不挖别人的建筑，绕路走
      try { movements.allowFreeMotion = false; } catch (e) { /* ignore */ }
      pf.setMovements(movements);
    } catch (e) {
      return false;
    }
    const goal = new pack.goals.GoalNear(target.x, target.y, target.z, range);
    const ent = bot.entity;
    const dist = ent && ent.position ? ent.position.distanceTo(target) : 10;
    const timeoutMs = Math.max(6000, Math.min(30000, 4000 + dist * 900));
    let timer = null;
    const timeout = new Promise((resolve) => {
      timer = setTimeout(() => {
        try { if (typeof pf.stop === 'function') pf.stop(); } catch (e) { /* ignore */ }
        resolve('timeout');
      }, timeoutMs);
    });
    let outcome = 'error';
    try {
      const run = (typeof pf.goto === 'function')
        ? pf.goto(goal).then(() => 'arrived').catch(() => 'error')
        : (() => {
            try { pf.setGoal(goal); } catch (e) { return Promise.resolve('error'); }
            return this._waitArrive(target, reach, timeoutMs).then((ok) => (ok ? 'arrived' : 'timeout'));
          })();
      outcome = await Promise.race([run, timeout]);
    } finally {
      if (timer) clearTimeout(timer);
    }
    const ok = this._inReach(target, reach);
    if (!ok) {
      this.log('info', `[投影打印] 寻路到 (${target.x}, ${target.y}, ${target.z}) 未到达（${outcome}）`);
    }
    return ok;
  }

  async _waitArrive(target, reach, timeoutMs) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline && !this.stopped) {
      if (this.paused) { await sleep(200); continue; }
      if (this._inReach(target, reach)) return true;
      await sleep(150);
    }
    if (!this._inReach(target, reach)) {
      const pf = this.bot && this.bot.pathfinder;
      try { if (pf && typeof pf.stop === 'function') pf.stop(); } catch (e) { /* ignore */ }
    }
    return this._inReach(target, reach);
  }

  _scaffoldItem() {
    const bot = this.bot;
    const pref = stripNs(this.opts.scaffoldBlock || '').trim().toLowerCase();
    let items = [];
    try { items = bot.inventory ? bot.inventory.items() : []; } catch (e) { items = []; }
    const blocksByName = (bot.registry && bot.registry.blocksByName) || {};
    const cands = items.filter((it) => {
      const n = stripNs(it.name);
      return !!(n && blocksByName[n]);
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

  _recordScaffold(pos) {
    if (!this._scaffold.some((s) => s.x === pos.x && s.y === pos.y && s.z === pos.z)) {
      this._scaffold.push({ x: pos.x, y: pos.y, z: pos.z });
    }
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
      this._recordScaffold({ x: below.position.x, y: below.position.y + 1, z: below.position.z });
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
      const ref = this._findReference(dest);
      if (!ref) return false;
      try { await bot.placeBlock(ref.block, ref.face); } catch (e) { return false; }
      this._recordScaffold({ x: dest.x, y: dest.y, z: dest.z });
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
      const pos = new Vec3(s.x, s.y, s.z);
      let b = null;
      try { b = bot.blockAt(pos); } catch (e) { b = null; }
      if (!b || isAirName(b.name)) continue;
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
        await bot.dig(b, true);
        removed += 1;
      } catch (e) {
        left += 1;
      }
      await sleep(80);
    }
    this._scaffold = [];
    if (removed || left) {
      this.log('info', `[投影打印] 脚手架已拆除 ${removed} 块` + (left ? `，${left} 块够不到未拆` : ''));
    }
  }

  // ------------------------------------------------------------------
  // 方块放置辅助
  // ------------------------------------------------------------------
  async _placeAt(pos, name) {
    const bot = this.bot;
    let item = null;
    if (this._creative()) {
      if (!(await this._creativeHoldBlock(name))) {
        return { ok: false, reason: '创造模式无法调出方块 ' + name };
      }
    } else {
      item = this._findItemFor(name, this._ctx.autoPick);
      if (!item) return { ok: false, missing: true, reason: '背包里没有 ' + name };
      try {
        if (!(bot.heldItem && bot.heldItem.name === item.name && bot.heldItem.slot === item.slot)) {
          await bot.equip(item, 'hand');
        }
      } catch (e) {
        return { ok: false, reason: '切换手持物品失败' };
      }
    }
    const ref = this._findReference(pos);
    if (!ref) return { ok: false, reason: '没有可依附的参照方块' };
    try {
      await bot.placeBlock(ref.block, ref.face);
    } catch (e) {
      const afterErr = bot.blockAt(pos);
      if (!(afterErr && afterErr.name === name)) {
        return { ok: false, reason: '放置失败: ' + ((e && e.message) || e) };
      }
    }
    const after = bot.blockAt(pos);
    if (after && after.name === name) return { ok: true };
    return { ok: false, reason: '放置后方块不匹配（当前 ' + (after ? after.name : '?') + '）' };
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

  async _digBlock(block) {
    const bot = this.bot;
    try {
      if (typeof bot.canDigBlock === 'function' && !bot.canDigBlock(block)) return false;
      await bot.dig(block, true);
      return true;
    } catch (e) {
      return false;
    }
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

  _findReference(pos) {
    const bot = this.bot;
    // 参照方块候选：先脚下（朝上放），再四个侧面，最后头顶（朝下放）
    const dirs = [[0, 1, 0], [1, 0, 0], [-1, 0, 0], [0, 0, 1], [0, 0, -1], [0, -1, 0]];
    for (const d of dirs) {
      const rp = pos.offset(-d[0], -d[1], -d[2]);
      let rb = null;
      try { rb = bot.blockAt(rp); } catch (e) { rb = null; }
      if (!rb) continue;
      if (isAirName(rb.name)) continue;
      if (rb.boundingBox === 'empty') continue;
      const n = String(rb.name || '');
      if (rb.liquid || n.includes('water') || n.includes('lava')) continue;
      return { block: rb, face: new Vec3(d[0], d[1], d[2]) };
    }
    return null;
  }
}

module.exports = {
  Printer, itemNameForBlock, stripNs, sortItems, buildRegionItems, isAirName,
  matchContainerType, normalizeContainers
};
