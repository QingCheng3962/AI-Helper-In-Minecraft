'use strict';

/**
 * features.js — 扩展功能（v0.4.3）的 Node 引擎侧实现。
 *
 * 把参考 Mod（Tweakeroo / TweakerMore / XPlus-AutoFish 等客户端 Fabric Mod）里
 * 适合「无头 mineflayer 机器人」的行为类功能移植到引擎侧：
 *   - 自动钓鱼（XPlus-AutoFish）：监听浮标粒子，上钩自动收杆、重抛
 *   - Tweakeroo 行为移植：快速左键/持续攻击/周期攻击、快速右键/持续使用/周期使用、
 *     自动工具切换、自动武器切换、快坏工具替换、主手补货、鞘翅自动换、空中自动放烟花、
 *     永久潜行/疾跑、放置前选方块、瞄准锁定
 *   - TweakerMore 行为移植：自动重生、安全挂机、自动清空/填充容器、自动放回同类物品
 *
 * 纯渲染/鼠标键盘类 tweak（自由视角、伽马覆写、禁用雾/实体渲染、缩放……）在无头机器人上
 * 没有意义，因此不在此实现。
 *
 * 配置结构与 Python 的 aafm_py/features.py 一致：{featureId: {enabled, ...params}}。
 * 由 bot_engine.js 创建并通过 applyConfig 热更新；投影打印在 printer.js 里。
 */

const TICK_MS = 100;

// 不算「敌对生物」的 mob（动物/村民/傀儡等）
const FRIENDLY_MOBS = new Set([
  'villager', 'wandering_trader', 'axolotl', 'allay', 'bee', 'cat', 'chicken', 'cow',
  'donkey', 'fox', 'goat', 'horse', 'iron_golem', 'llama', 'mooshroom', 'mule',
  'ocelot', 'panda', 'parrot', 'pig', 'polar_bear', 'rabbit', 'sheep', 'skeleton_horse',
  'snow_golem', 'squid', 'glow_squid', 'strider', 'trader_llama', 'turtle', 'wolf',
  'camel', 'sniffer', 'frog', 'tadpole', 'armadillo', 'armor_stand', 'happy_ghast',
  'cod', 'salmon', 'pufferfish', 'tropical_fish', 'dolphin', 'bat', 'endermite', 'silverfish'
]);

const TIERS = [
  ['netherite', 7], ['diamond', 6], ['iron', 5], ['stone', 4],
  ['golden', 3], ['wooden', 2], ['leather', 1], ['chainmail', 4]
];

function itemTier(name) {
  const n = String(name || '');
  for (const [key, score] of TIERS) {
    if (n.startsWith(key)) return score;
  }
  return 0;
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, Math.max(0, Number(ms) || 0)));
}

function heldItemType(bot) {
  return (bot && bot.heldItem) ? bot.heldItem.type : null;
}

function remainingDurability(item) {
  if (!item || !item.maxDurability) return null;
  try {
    const used = Number(item.durabilityUsed || 0);
    return Number(item.maxDurability) - used;
  } catch (e) {
    return null;
  }
}

function blockNameLower(block) {
  return String((block && block.name) || '').toLowerCase();
}

function preferredToolKind(block) {
  const n = blockNameLower(block);
  if (!n) return '';
  if (/(_log|_wood|_planks|_stem|_hyphae|crafting_table|chest|bookshelf|fence|door|trapdoor|sign|barrel|composter|loom|cartography|smithing|fletching|grindstone|lectern|note_block|jukebox|beehive|bee_nest|ladder|scaffolding)/.test(n)) return 'axe';
  if (/(leaves|wool|web|moss|hay_block|vine)/.test(n)) return 'shears';
  if (/(dirt|grass_block|sand|gravel|clay|soul_|farmland|snow|mycelium|podzol|mud)/.test(n)) return 'shovel';
  if (/(stone|cobble|ore|deepslate|brick|terracotta|netherrack|obsidian|_block|furnace|anvil|concrete|quartz|granite|diorite|andesite|tuff|prismarine|basalt|blackstone|amethyst|copper)/.test(n)) return 'pickaxe';
  return '';
}

class FeatureManager {
  /**
   * @param {object} bot mineflayer bot
   * @param {{log?: Function, emit?: Function}} deps
   */
  constructor(bot, deps) {
    this.bot = bot;
    this.log = (deps && deps.log) || ((level, message) => {
      process.stderr.write(`[features:${level}] ${message}\n`);
    });
    this.emit = (deps && deps.emit) || (() => {});
    this.cfg = {};
    this._timer = null;
    this._lastRun = {};
    this._last = {};
    this._af = null;                 // 自动钓鱼状态机
    this._afWarnAt = 0;
    this._afBite = false;
    this._eqFailAt = {};
    this._containerBusy = false;
    this._areaBusy = false;
    this._areaStop = false;
    this.printerActive = false;
    this._afk = { at: 0, pos: null };
    this._lastWeaponEquipAt = 0;
    this._lastFireworkAt = 0;
    this._origDig = null;
    this._origPlaceBlock = null;

    this._hookBot();
    this._startTimer();
  }

  // ------------------------------------------------------------------
  // 配置
  // ------------------------------------------------------------------
  enabled(fid) {
    const c = this.cfg && this.cfg[fid];
    return !!(c && c.enabled);
  }

  conf(fid) {
    const c = this.cfg && this.cfg[fid];
    return (c && typeof c === 'object') ? c : {};
  }

  num(fid, key, fallback) {
    const v = Number(this.conf(fid)[key]);
    return Number.isFinite(v) ? v : fallback;
  }

  applyConfig(features) {
    const prev = this.cfg || {};
    const next = (features && typeof features === 'object') ? features : {};
    // 永久潜行 / 疾跑关闭时把控制状态复原
    if (prev.permanent_sneak && prev.permanent_sneak.enabled && !(next.permanent_sneak && next.permanent_sneak.enabled)) {
      this._safeControl('sneak', false);
    }
    if (prev.permanent_sprint && prev.permanent_sprint.enabled && !(next.permanent_sprint && next.permanent_sprint.enabled)) {
      this._safeControl('sprint', false);
    }
    if (!(next.autofish && next.autofish.enabled)) {
      if (this._af) {
        this._af = null;
        this._afBite = false;
      }
    }
    this.cfg = next;
  }

  // ------------------------------------------------------------------
  // 事件挂钩
  // ------------------------------------------------------------------
  _hookBot() {
    const bot = this.bot;
    if (!bot) return;
    // 自动工具切换：在每次挖掘前选好最佳工具
    if (typeof bot.dig === 'function') {
      this._origDig = bot.dig.bind(bot);
      const orig = this._origDig;
      bot.dig = async (block, ...rest) => {
        if (this.enabled('auto_tool_switch')) {
          try { await this._equipBestTool(block); } catch (e) { /* ignore */ }
        }
        return orig(block, ...rest);
      };
    }
    // 放置前自动选方块
    if (typeof bot.placeBlock === 'function') {
      this._origPlaceBlock = bot.placeBlock.bind(bot);
      const orig = this._origPlaceBlock;
      bot.placeBlock = async (refBlock, faceVec, ...rest) => {
        if (this.enabled('pick_before_place')) {
          try { await this._pickBeforePlace(); } catch (e) { /* ignore */ }
        }
        return orig(refBlock, faceVec, ...rest);
      };
    }
    try {
      bot.on('particle', (p) => this._onParticle(p));
    } catch (e) { /* ignore */ }
    try {
      bot.on('windowOpen', (win) => {
        this._onWindowOpen(win).catch((e) => {
          this.log('warn', '[容器功能] 处理容器出错: ' + ((e && e.message) || e));
        });
      });
    } catch (e) { /* ignore */ }
    try {
      bot.on('death', () => {
        if (!this.enabled('auto_respawn')) return;
        setTimeout(() => {
          try { if (typeof bot.respawn === 'function') bot.respawn(); } catch (e) { /* ignore */ }
        }, 800);
      });
    } catch (e) { /* ignore */ }
  }

  _startTimer() {
    if (this._timer) return;
    this._timer = setInterval(() => {
      try { this._tick(); } catch (e) {
        // 单个 tick 出错不能把整个引擎带崩
        if (Date.now() - (this._tickErrAt || 0) > 5000) {
          this._tickErrAt = Date.now();
          this.log('warn', '[扩展功能] tick 出错: ' + ((e && e.message) || e));
        }
      }
    }, TICK_MS);
    if (this._timer.unref) {
      try { this._timer.unref(); } catch (e) { /* ignore */ }
    }
  }

  stop() {
    if (this._timer) {
      clearInterval(this._timer);
      this._timer = null;
    }
    this._af = null;
    this._areaStop = true;
  }

  setPrinterActive(active) {
    this.printerActive = !!active;
    if (this.printerActive) this._areaStop = true;
  }

  // ------------------------------------------------------------------
  // 小工具
  // ------------------------------------------------------------------
  _ready() {
    return !!(this.bot && this.bot.entity && this.bot.entity.position);
  }

  _safeControl(key, value) {
    try { this.bot.setControlState(key, !!value); } catch (e) { /* ignore */ }
  }

  _shouldRun(fid, intervalMs, now) {
    const last = this._lastRun[fid] || 0;
    if (now - last < Math.max(10, Number(intervalMs) || 0)) return false;
    this._lastRun[fid] = now;
    return true;
  }

  _nearestTarget(range, includePlayers) {
    const bot = this.bot;
    if (!this._ready()) return null;
    const me = bot.entity.position;
    let best = null;
    let bestDist = Number(range) || 4;
    const ents = bot.entities || {};
    for (const id of Object.keys(ents)) {
      const e = ents[id];
      if (!e || e === bot.entity || !e.position) continue;
      let ok = false;
      if (e.type === 'mob') {
        ok = !FRIENDLY_MOBS.has(String(e.name || ''));
      } else if (e.type === 'player') {
        ok = !!includePlayers && e.username !== bot.username;
      }
      if (!ok) continue;
      const d = e.position.distanceTo(me);
      if (d <= bestDist) {
        bestDist = d;
        best = e;
      }
    }
    return best;
  }

  _inventoryItems() {
    try {
      return this.bot.inventory ? this.bot.inventory.items() : [];
    } catch (e) {
      return [];
    }
  }

  async _equip(item, destination) {
    if (!item) return false;
    try {
      if (this.bot.heldItem && destination === 'hand'
          && this.bot.heldItem.type === item.type
          && this.bot.heldItem.slot === item.slot) {
        return true;
      }
      await this.bot.equip(item, destination || 'hand');
      return true;
    } catch (e) {
      return false;
    }
  }

  async _equipBestTool(block) {
    const bot = this.bot;
    if (!this._ready() || !block) return;
    const items = this._inventoryItems();
    if (!items.length) return;
    const want = preferredToolKind(block);
    const canHarvest = (item) => {
      try {
        if (typeof block.canHarvest === 'function') return block.canHarvest(item.type);
      } catch (e) { /* ignore */ }
      return true;
    };
    const scored = [];
    for (const it of items) {
      const name = String(it.name || '');
      const isTool = /(pickaxe|axe|shovel|hoe|shears|sword)$/.test(name);
      if (!isTool) continue;
      let match = true;
      if (want === 'shears') match = /shears$/.test(name);
      else if (want) match = name.endsWith('_' + want) || name === want;
      // 剑能挖的少，通常不优先
      if (/sword$/.test(name) && want !== '') match = false;
      if (!match) continue;
      if (!canHarvest(it)) continue;
      scored.push(it);
    }
    if (!scored.length) {
      // 退路：任何能采集该方块的工具
      for (const it of items) {
        if (canHarvest(it)) scored.push(it);
      }
    }
    if (!scored.length) return;
    scored.sort((a, b) => {
      const ta = itemTier(a.name), tb = itemTier(b.name);
      if (ta !== tb) return tb - ta;
      const da = remainingDurability(a), db = remainingDurability(b);
      return (db == null ? 1e9 : db) - (da == null ? 1e9 : da);
    });
    await this._equip(scored[0], 'hand');
  }

  async _pickBeforePlace() {
    const bot = this.bot;
    if (!this._ready()) return;
    let target = null;
    try {
      if (typeof bot.blockAtCursor === 'function') target = bot.blockAtCursor(4.5);
    } catch (e) { target = null; }
    if (!target || !target.name || /^(air|cave_air|void_air)$/.test(target.name)) return;
    const items = this._inventoryItems().filter((it) => String(it.name || '') === target.name);
    if (!items.length) return;
    if (bot.heldItem && bot.heldItem.name === target.name) return;
    await this._equip(items[0], 'hand');
  }

  async _equipBestWeapon(range, includePlayers) {
    const bot = this.bot;
    if (!this._ready()) return false;
    const target = this._nearestTarget(range || 6, includePlayers);
    if (!target) return false;
    const items = this._inventoryItems();
    const weapons = [];
    for (const it of items) {
      const name = String(it.name || '');
      if (!/(sword|axe|trident|mace)$/.test(name)) continue;
      let score = itemTier(name);
      if (/sword$/.test(name)) score += 10;
      else if (/axe$/.test(name)) score += 6;
      else if (/trident$/.test(name)) score += 8;
      else if (/mace$/.test(name)) score += 7;
      weapons.push({ it, score });
    }
    if (!weapons.length) return false;
    weapons.sort((a, b) => b.score - a.score);
    const best = weapons[0].it;
    if (bot.heldItem && bot.heldItem.name === best.name) return false;
    return this._equip(best, 'hand');
  }

  // ------------------------------------------------------------------
  // 攻击 / 使用
  // ------------------------------------------------------------------
  doAttack(range, includePlayers) {
    const bot = this.bot;
    if (!this._ready()) return false;
    const target = this._nearestTarget(range || 4, includePlayers);
    if (!target) return false;
    try {
      const h = Number(target.height) || 1.6;
      const p = bot.lookAt(target.position.offset(0, h * 0.7, 0), true);
      if (p && typeof p.catch === 'function') p.catch(() => {});
      bot.attack(target);
      return true;
    } catch (e) {
      return false;
    }
  }

  doUse() {
    const bot = this.bot;
    if (!this._ready()) return false;
    let block = null;
    try {
      if (typeof bot.blockAtCursor === 'function') block = bot.blockAtCursor(4.5);
    } catch (e) { block = null; }
    try {
      if (block && block.name && !/^(air|cave_air|void_air)$/.test(block.name)) {
        const p = bot.activateBlock(block);
        if (p && typeof p.catch === 'function') p.catch(() => {});
      } else {
        bot.activateItem();
      }
      return true;
    } catch (e) {
      return false;
    }
  }

  // ------------------------------------------------------------------
  // 自动钓鱼
  // ------------------------------------------------------------------
  _findBobber() {
    const ents = (this.bot && this.bot.entities) || {};
    for (const id of Object.keys(ents)) {
      const e = ents[id];
      if (!e || !e.position) continue;
      const n = String(e.name || '');
      if (n === 'fishing_bobber' || n === 'fishing_hook') return e;
    }
    return null;
  }

  _onParticle(p) {
    if (!this._af || !this.enabled('autofish')) return;
    if (this._af.state !== 'waiting') return;
    const name = String((p && (p.name || p.id)) || '');
    if (name !== 'fishing' && name !== 'bubble') return;
    if (Number(p.count || 0) !== 6) return;
    const bob = this._findBobber();
    if (!bob) return;
    const pos = p.position;
    if (!pos) return;
    const dx = Number(pos.x) - bob.position.x;
    const dz = Number(pos.z) - bob.position.z;
    if (Math.hypot(dx, dz) > 1.8) return;
    this._afBite = true;
  }

  async _ensureRod() {
    const bot = this.bot;
    if (bot.heldItem && bot.heldItem.name === 'fishing_rod') return true;
    const rod = this._inventoryItems().find((it) => it.name === 'fishing_rod');
    if (!rod) return false;
    return this._equip(rod, 'hand');
  }

  _tickAutofish(now) {
    const bot = this.bot;
    if (!this._ready()) return;
    const c = this.conf('autofish');
    if (!c.enabled) {
      if (this._af) this._af = null;
      return;
    }
    const reelDelay = Math.max(0, Number(c.reelDelayMs) || 0);
    const recastDelay = Math.max(0, Number(c.recastDelayMs) || 0);
    const timeoutMs = Math.max(0, Number(c.timeoutSeconds) || 0) * 1000;
    if (!this._af) {
      this._af = { state: 'idle', nextAt: now, castAt: 0, caught: 0, casts: 0 };
      this._afBite = false;
    }
    const af = this._af;

    if (af.state === 'idle') {
      if (now < af.nextAt) return;
      const held = bot.heldItem;
      if (!held || held.name !== 'fishing_rod') {
        if (c.autoEquipRod) {
          if (now - (af.equipAt || 0) > 1500) {
            af.equipAt = now;
            this._ensureRod().then((ok) => {
              if (!ok && Date.now() - this._afWarnAt > 5000) {
                this._afWarnAt = Date.now();
                this.log('warn', '[自动钓鱼] 背包里找不到钓鱼竿，请给机器人一把钓鱼竿。');
              }
            }).catch(() => {});
          }
        } else if (now - this._afWarnAt > 5000) {
          this._afWarnAt = now;
          this.log('warn', '[自动钓鱼] 未手持钓鱼竿（配置里可打开「自动手持钓鱼竿」）。');
        }
        af.nextAt = now + 300;
        return;
      }
      try { bot.activateItem(); } catch (e) { /* ignore */ }
      af.state = 'waiting';
      af.castAt = now;
      af.casts += 1;
      af.warned = false;
      return;
    }

    if (af.state === 'waiting') {
      if (this._afBite) {
        this._afBite = false;
        af.state = 'bite';
        af.biteAt = now;
        af.timedOut = false;
        return;
      }
      if (timeoutMs > 0 && now - af.castAt > timeoutMs) {
        af.state = 'bite';
        af.biteAt = now;
        af.timedOut = true;
      }
      return;
    }

    if (af.state === 'bite') {
      if (now - af.biteAt < reelDelay) return;
      try { bot.activateItem(); } catch (e) { /* ignore */ }
      if (!af.timedOut) {
        af.caught += 1;
        if (af.caught === 1 || af.caught % 10 === 0) {
          this.log('info', `[自动钓鱼] 已上钩 ${af.caught} 条（第 ${af.caught} 条）`);
        }
      } else {
        this.log('info', '[自动钓鱼] 等待超时，收杆重抛');
      }
      af.state = 'recast';
      af.nextAt = now + recastDelay;
      return;
    }

    if (af.state === 'recast') {
      if (now < af.nextAt) return;
      af.state = 'idle';
      af.nextAt = now;
    }
  }

  // ------------------------------------------------------------------
  // 容器（TweakerMore 移植）
  // ------------------------------------------------------------------
  async _onWindowOpen(window) {
    const bot = this.bot;
    if (!window || window === bot.inventory) return;
    if (Number(window.id) === 0 || window.id === undefined) return;
    if (this.printerActive) return; // 投影打印取材料时自己管容器，别抢着清空/填充
    const invStart = Number(window.inventoryStart);
    if (!(invStart > 0)) return;
    if (!(this.enabled('auto_clean_container') || this.enabled('auto_put_back_item')
          || this.enabled('auto_fill_container'))) return;
    if (this._containerBusy) return;
    this._containerBusy = true;
    try {
      await sleep(350);  // 等容器槽位同步
      if (bot.currentWindow !== window) return;
      if (this.enabled('auto_clean_container')) await this._autoClean(window);
      if (this.enabled('auto_put_back_item')) await this._autoPutBack(window);
      if (this.enabled('auto_fill_container')) await this._autoFill(window);
    } finally {
      this._containerBusy = false;
    }
  }

  _containerSlotCount(window) {
    const invStart = Number(window.inventoryStart);
    return (invStart > 0) ? invStart : 0;
  }

  async _autoClean(window) {
    const bot = this.bot;
    const c = this.conf('auto_clean_container');
    const listType = String(c.listType || 'all');
    const list = new Set(String(c.items || '').split(/[,\s，]+/)
      .map((s) => s.trim().toLowerCase()).filter(Boolean));
    const n = this._containerSlotCount(window);
    const targets = [];
    for (let i = 0; i < n; i++) {
      const it = window.slots[i];
      if (!it) continue;
      const name = String(it.name || '').toLowerCase();
      let drop = false;
      if (listType === 'whitelist') drop = list.has(name);
      else if (listType === 'blacklist') drop = !list.has(name);
      else drop = true;
      if (drop) targets.push(i);
    }
    for (const slot of targets) {
      if (bot.currentWindow !== window) return;
      try {
        await bot.clickWindow(slot, 0, 0);     // 拿起整组到鼠标
        await bot.clickWindow(-999, 0, 0);     // 点到窗口外 → 丢出去
      } catch (e) { /* ignore */ }
      await sleep(70);
    }
    if (targets.length) {
      this.log('info', `[自动清空容器] 已丢出 ${targets.length} 组物品`);
    }
    if (targets.length && c.closeAfter !== false) {
      try { await bot.closeWindow(window); } catch (e) { /* ignore */ }
    }
  }

  async _autoPutBack(window) {
    const bot = this.bot;
    const n = this._containerSlotCount(window);
    const contained = new Set();
    for (let i = 0; i < n; i++) {
      const it = window.slots[i];
      if (it && it.name) contained.add(String(it.name).toLowerCase());
    }
    if (!contained.size) return;
    const invStart = Number(window.inventoryStart);
    const invEnd = Number(window.inventoryEnd) || window.slots.length;
    const moves = [];
    for (let i = invStart; i < invEnd; i++) {
      const it = window.slots[i];
      if (it && it.name && contained.has(String(it.name).toLowerCase())) moves.push(i);
    }
    for (const slot of moves) {
      if (bot.currentWindow !== window) return;
      try {
        await bot.clickWindow(slot, 0, 1);     // shift 点击：放回容器
      } catch (e) { /* ignore */ }
      await sleep(70);
    }
    if (moves.length) {
      this.log('info', `[自动放回同类物品] 已放回 ${moves.length} 组`);
    }
  }

  async _autoFill(window) {
    const bot = this.bot;
    const c = this.conf('auto_fill_container');
    const threshold = Math.max(1, Number(c.threshold) || 8);
    const n = this._containerSlotCount(window);
    const invStart = Number(window.inventoryStart);
    const invEnd = Number(window.inventoryEnd) || window.slots.length;
    for (let round = 0; round < 64; round++) {
      if (bot.currentWindow !== window) return;
      // 找一个空的容器槽位
      let emptySlot = -1;
      for (let i = 0; i < n; i++) {
        if (!window.slots[i]) { emptySlot = i; break; }
      }
      if (emptySlot < 0) break;
      // 找背包里数量最多的物品堆
      let best = null;
      for (let i = invStart; i < invEnd; i++) {
        const it = window.slots[i];
        if (!it || !it.name) continue;
        if ((Number(it.count) || 0) < threshold) continue;
        if (!best || (Number(it.count) || 0) > (Number(best.it.count) || 0)) {
          best = { it, slot: i };
        }
      }
      if (!best) break;
      try {
        await bot.moveSlotItem(best.slot, emptySlot);
      } catch (e) { break; }
      await sleep(70);
    }
  }

  // ------------------------------------------------------------------
  // 容器区域（v0.4.3）：起止坐标包围盒内找容器 → 拿取 / 补充
  // ------------------------------------------------------------------
  _matchContainerType(name, type) {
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

  _parseItemList(text) {
    const set = new Set();
    const parts = String(text || '').split(/[,\s，、]+/);
    for (const raw of parts) {
      let s = String(raw || '').trim().toLowerCase();
      if (!s) continue;
      if (s.startsWith('minecraft:')) s = s.slice('minecraft:'.length);
      set.add(s);
    }
    return set;
  }

  _regionBounds(c) {
    const xs = [Number(c.x1) || 0, Number(c.x2) || 0];
    const ys = [Number(c.y1) || 0, Number(c.y2) || 0];
    const zs = [Number(c.z1) || 0, Number(c.z2) || 0];
    return {
      min: { x: Math.floor(Math.min(...xs)), y: Math.floor(Math.min(...ys)), z: Math.floor(Math.min(...zs)) },
      max: { x: Math.floor(Math.max(...xs)), y: Math.floor(Math.max(...ys)), z: Math.floor(Math.max(...zs)) }
    };
  }

  _scanAreaContainers(c) {
    const bot = this.bot;
    if (!this._ready()) return [];
    const type = String(c.containerType || 'chest');
    const { min, max } = this._regionBounds(c);
    const vol = (max.x - min.x + 1) * (max.y - min.y + 1) * (max.z - min.z + 1);
    if (vol > 200000) {
      this.log('warn', `[容器区域] 区域太大（${vol} 格），只扫描前 200000 格，请缩小起止坐标。`);
    }
    const found = [];
    let scanned = 0;
    for (let y = min.y; y <= max.y; y++) {
      for (let z = min.z; z <= max.z; z++) {
        for (let x = min.x; x <= max.x; x++) {
          if (++scanned > 200000) return found;
          let block = null;
          try { block = bot.blockAt(new (this._vec3())(x, y, z)); } catch (e) { block = null; }
          if (!block || !block.name) continue;
          if (!this._matchContainerType(block.name, type)) continue;
          found.push({ pos: { x, y, z }, block });
        }
      }
    }
    return found;
  }

  _vec3() {
    if (!this._Vec3) {
      try { this._Vec3 = require('vec3'); } catch (e) { this._Vec3 = null; }
    }
    return this._Vec3;
  }

  async _gotoNearBlock(block, reach) {
    const bot = this.bot;
    if (!this._ready()) return false;
    const pos = bot.entity.position;
    const bp = block.position;
    const d = Math.sqrt((pos.x - (bp.x + 0.5)) ** 2 + (pos.y - (bp.y + 0.5)) ** 2 + (pos.z - (bp.z + 0.5)) ** 2);
    if (d <= (reach || 4.2)) return true;
    if (!bot.pathfinder || !this._goals || !this._movements) {
      const p = require('mineflayer-pathfinder');
      this._goals = p.goals;
      this._movements = p.Movements;
    }
    if (!bot.pathfinder || !this._goals || !this._movements) return false;
    try {
      bot.pathfinder.setMovements(new this._movements(bot));
      bot.pathfinder.setGoal(new this._goals.GoalNear(bp.x, bp.y, bp.z, 2));
    } catch (e) {
      return false;
    }
    const deadline = Date.now() + 8000;
    while (Date.now() < deadline) {
      if (!this._ready()) return false;
      const p = bot.entity.position;
      const dist = Math.sqrt((p.x - (bp.x + 0.5)) ** 2 + (p.y - (bp.y + 0.5)) ** 2 + (p.z - (bp.z + 0.5)) ** 2);
      if (dist <= (reach || 4.2)) return true;
      await sleep(200);
    }
    try { if (bot.pathfinder) bot.pathfinder.stop(); } catch (e) { /* ignore */ }
    return false;
  }

  async _processAreaContainer(entry, c) {
    const bot = this.bot;
    const takeSet = this._parseItemList(c.takeItems);
    const putSet = this._parseItemList(c.putItems);
    const takeAll = takeSet.size === 0;
    if (!takeAll && putSet.size === 0 && takeSet.size === 0) return { took: 0, put: 0 };
    const near = await this._gotoNearBlock(entry.block, 4.2);
    if (!near) {
      this.log('warn', `[容器区域] 够不到容器 (${entry.pos.x}, ${entry.pos.y}, ${entry.pos.z})，跳过`);
      return { took: 0, put: 0 };
    }
    let win = null;
    try {
      win = await bot.openContainer(entry.block);
    } catch (e) {
      this.log('warn', `[容器区域] 打开容器失败 (${entry.pos.x}, ${entry.pos.y}, ${entry.pos.z}): ${(e && e.message) || e}`);
      return { took: 0, put: 0 };
    }
    let took = 0;
    let put = 0;
    try {
      await sleep(300);
      const invStart = Number(win.inventoryStart) || 0;
      const invEnd = Number(win.inventoryEnd) || win.slots.length;
      const containerSlots = invStart > 0 ? invStart : Math.max(0, win.slots.length - 36);
      // 1) 拿取：容器槽位里匹配的物品 shift 点击进背包
      for (let i = 0; i < containerSlots; i++) {
        const it = win.slots[i];
        if (!it || !it.name) continue;
        const n = String(it.name).toLowerCase();
        if (!takeAll && !takeSet.has(n)) continue;
        if (this._areaStop) break;
        try {
          await bot.clickWindow(i, 0, 1);
          took += 1;
        } catch (e) { /* ignore */ }
        await sleep(80);
      }
      // 2) 补充：背包里匹配 putSet 的物品 shift 点击放进容器
      if (putSet.size > 0) {
        for (let i = invStart; i < invEnd; i++) {
          const it = win.slots[i];
          if (!it || !it.name) continue;
          const n = String(it.name).toLowerCase();
          if (!putSet.has(n)) continue;
          if (this._areaStop) break;
          try {
            await bot.clickWindow(i, 0, 1);
            put += 1;
          } catch (e) { /* ignore */ }
          await sleep(80);
        }
      }
    } finally {
      if (win && c.closeAfter !== false) {
        try { await bot.closeWindow(win); } catch (e) { /* ignore */ }
      }
    }
    return { took, put };
  }

  async _tickContainerArea(now) {
    if (this._areaBusy) return;
    if (!this.enabled('container_area')) {
      this._areaStop = true;
      this._areaBusy = false;
      this._containerBusy = false;
      return;
    }
    const c = this.conf('container_area');
    const interval = Math.max(5, Number(c.intervalSeconds) || 30) * 1000;
    if (!this._shouldRun('container_area', interval, now)) return;
    this._areaStop = false;
    this._areaBusy = true;
    try {
      const found = this._scanAreaContainers(c);
      if (!found.length) {
        this.log('info', `[容器区域] 区域内未找到 ${c.containerType || 'chest'} 类型的容器`);
        return;
      }
      // 离自己近的先处理
      const me = this._ready() ? this.bot.entity.position : null;
      if (me) {
        found.sort((a, b) => {
          const da = Math.hypot(a.pos.x - me.x, a.pos.y - me.y, a.pos.z - me.z);
          const db = Math.hypot(b.pos.x - me.x, b.pos.y - me.y, b.pos.z - me.z);
          return da - db;
        });
      }
      let totalTook = 0;
      let totalPut = 0;
      let handled = 0;
      this._containerBusy = true;
      try {
        for (const entry of found) {
          if (this._areaStop || !this.enabled('container_area')) break;
          const r = await this._processAreaContainer(entry, c);
          totalTook += r.took;
          totalPut += r.put;
          if (r.took || r.put) handled += 1;
        }
      } finally {
        this._containerBusy = false;
      }
      this.log('info', `[容器区域] 扫描到 ${found.length} 个容器，处理 ${handled} 个：拿取 ${totalTook} 组，补充 ${totalPut} 组`);
    } catch (e) {
      this.log('warn', '[容器区域] 执行出错: ' + ((e && e.message) || e));
    } finally {
      this._areaBusy = false;
    }
  }

  // ------------------------------------------------------------------
  // tick（100ms）
  // ------------------------------------------------------------------
  _tick() {
    const now = Date.now();
    const bot = this.bot;
    if (!this._ready()) return;

    // ---- 容器区域常驻循环（在打印时不抢操作）----
    if (!this.printerActive) {
      this._tickContainerArea(now).catch((e) => {
        this.log('warn', '[容器区域] ' + ((e && e.message) || e));
      });
    }

    // ---- 自动钓鱼 ----
    this._tickAutofish(now);

    // ---- 攻击类 ----
    const atk = (fid, interval, range, incPlayers) => {
      if (!this.enabled(fid)) return;
      if (!this._shouldRun(fid, interval, now)) return;
      this.doAttack(range, incPlayers);
    };
    {
      const c = this.conf('fast_attack');
      atk('fast_attack', Number(c.intervalMs) || 100, Number(c.range) || 4, !!c.includePlayers);
    }
    {
      const c = this.conf('hold_attack');
      atk('hold_attack', 250, Number(c.range) || 4, !!c.includePlayers);
    }
    {
      const c = this.conf('periodic_attack');
      atk('periodic_attack', Number(c.intervalMs) || 1000, Number(c.range) || 4, !!c.includePlayers);
    }

    // ---- 使用类 ----
    const use = (fid, interval) => {
      if (!this.enabled(fid)) return;
      if (!this._shouldRun(fid, interval, now)) return;
      this.doUse();
    };
    use('fast_use', this.num('fast_use', 'intervalMs', 100));
    use('hold_use', this.num('hold_use', 'intervalMs', 250));
    use('periodic_use', this.num('periodic_use', 'intervalMs', 1000));

    // ---- 自动武器 ----
    if (this.enabled('auto_weapon_switch') && this._shouldRun('auto_weapon_switch', 500, now)) {
      const c = this.conf('auto_weapon_switch');
      if (now - this._lastWeaponEquipAt > 1500) {
        this._equipBestWeapon(Number(c.range) || 6, !!c.includePlayers)
          .then((ok) => { if (ok) this._lastWeaponEquipAt = Date.now(); })
          .catch(() => {});
      }
    }

    // ---- 快坏工具替换 ----
    if (this.enabled('swap_broken_tools') && this._shouldRun('swap_broken_tools', 1000, now)) {
      this._tickBrokenTools();
    }

    // ---- 主手补货 ----
    if (this.enabled('hand_restock') && this._shouldRun('hand_restock', 1000, now)) {
      this._tickRestock();
    }

    // ---- 鞘翅自动换 ----
    if (this.enabled('auto_switch_elytra') && this._shouldRun('auto_switch_elytra', 1000, now)) {
      this._tickElytra();
    }

    // ---- 空中自动放烟花 ----
    if (this.enabled('auto_switch_rockets') && this._shouldRun('auto_switch_rockets', 250, now)) {
      this._tickRockets(now);
    }

    // ---- 瞄准锁定 ----
    if (this.enabled('aim_lock') && this._shouldRun('aim_lock', 100, now)) {
      const c = this.conf('aim_lock');
      const target = this._nearestTarget(Number(c.range) || 6, !!c.includePlayers);
      if (target) {
        try {
          const h = Number(target.height) || 1.6;
          const p = bot.lookAt(target.position.offset(0, h * 0.7, 0), true);
          if (p && typeof p.catch === 'function') p.catch(() => {});
        } catch (e) { /* ignore */ }
      }
    }

    // ---- 永久潜行 / 疾跑 ----
    if (this.enabled('permanent_sneak')) this._safeControl('sneak', true);
    if (this.enabled('permanent_sprint')) this._safeControl('sprint', true);

    // ---- 安全挂机 ----
    if (this.enabled('safe_afk') && this._shouldRun('safe_afk', 1000, now)) {
      this._tickSafeAfk(now);
    }
  }

  _tickBrokenTools() {
    const bot = this.bot;
    const held = bot.heldItem;
    if (!held || !held.maxDurability) return;
    const threshold = Math.max(0, Number(this.conf('swap_broken_tools').threshold) || 0);
    const left = remainingDurability(held);
    if (left == null || left > threshold) return;
    const name = String(held.name || '');
    if (!/(pickaxe|axe|shovel|hoe|shears|sword)$/.test(name)) return;
    const cands = this._inventoryItems().filter((it) => {
      if (!it || it.name !== name) return false;
      const r = remainingDurability(it);
      return r == null || r > left;
    });
    if (!cands.length) return;
    cands.sort((a, b) => (remainingDurability(b) || 0) - (remainingDurability(a) || 0));
    this._equip(cands[0], 'hand').catch(() => {});
  }

  _tickRestock() {
    const bot = this.bot;
    const held = bot.heldItem;
    if (!held || !held.name) return;
    const name = String(held.name);
    // 只补可以堆叠的消耗品（工具/装备不补）
    const maxStack = (held.stackSize !== undefined) ? Number(held.stackSize) : 64;
    if (!(Number(held.count) < maxStack)) return;
    const threshold = Math.max(0, Number(this.conf('hand_restock').threshold) || 0);
    if (Number(held.count) > threshold) return;
    const cands = this._inventoryItems().filter((it) => {
      if (!it || it.name !== name) return false;
      if (it.slot === held.slot) return false;
      return Number(it.count) > Number(held.count);
    });
    if (!cands.length) return;
    cands.sort((a, b) => Number(b.count) - Number(a.count));
    this._equip(cands[0], 'hand').catch(() => {});
  }

  _tickElytra() {
    const bot = this.bot;
    let chest = null;
    try { chest = bot.inventory && bot.inventory.slots ? bot.inventory.slots[6] : null; } catch (e) { chest = null; }
    if (!chest || String(chest.name || '') !== 'elytra') return;
    const threshold = Math.max(0, Number(this.conf('auto_switch_elytra').threshold) || 0);
    const left = remainingDurability(chest);
    if (left == null || left > threshold) return;
    const alt = this._inventoryItems().find((it) => it && it.name === 'elytra' && it.slot !== chest.slot
      && (remainingDurability(it) == null || remainingDurability(it) > left));
    if (!alt) return;
    this._equip(alt, 'torso').catch(() => {});
  }

  _tickRockets(now) {
    const bot = this.bot;
    if (!this._ready()) return;
    const minInterval = Math.max(100, Number(this.conf('auto_switch_rockets').minIntervalMs) || 1500);
    if (now - this._lastFireworkAt < minInterval) return;
    let chest = null;
    try { chest = bot.inventory && bot.inventory.slots ? bot.inventory.slots[6] : null; } catch (e) { chest = null; }
    if (!chest || String(chest.name || '') !== 'elytra') return;
    const ent = bot.entity;
    if (ent.onGround) return;
    const vy = ent.velocity ? Number(ent.velocity.y) : (ent.vel ? Number(ent.vel.y) : 0);
    if (!(vy < -0.35)) return;
    const rocket = this._inventoryItems().find((it) => it && String(it.name || '').includes('firework_rocket'));
    if (!rocket) return;
    this._lastFireworkAt = now;
    const fire = () => {
      try { bot.activateItem(); } catch (e) { /* ignore */ }
    };
    if (bot.heldItem && String(bot.heldItem.name || '').includes('firework_rocket')) {
      fire();
    } else {
      this._equip(rocket, 'hand').then((ok) => { if (ok) fire(); }).catch(() => {});
    }
  }

  _tickSafeAfk(now) {
    const bot = this.bot;
    if (!this._ready()) return;
    const c = this.conf('safe_afk');
    const interval = Math.max(5, Number(c.intervalSeconds) || 30) * 1000;
    if (!this._afk.at) {
      this._afk.at = now;
      this._afk.pos = bot.entity.position.clone ? bot.entity.position.clone() : null;
      return;
    }
    if (now - this._afk.at < interval) return;
    this._afk.at = now;
    // 只有没动的时候才做动作，避免打断正常行走 / 打印
    const pos = bot.entity.position;
    const prev = this._afk.pos;
    this._afk.pos = pos.clone ? pos.clone() : null;
    if (prev && prev.distanceTo && prev.distanceTo(pos) > 1.0) return;
    if (this.enabled('permanent_sneak')) {
      // 潜行已开时用跳跃代替
      this._safeControl('jump', true);
      setTimeout(() => this._safeControl('jump', false), 180);
    } else {
      this._safeControl('sneak', true);
      setTimeout(() => {
        if (!this.enabled('permanent_sneak')) this._safeControl('sneak', false);
      }, 300);
    }
    try {
      const yaw = Number(bot.entity.yaw) || 0;
      const p = bot.look(yaw + 0.2, Number(bot.entity.pitch) || 0, true);
      if (p && typeof p.catch === 'function') p.catch(() => {});
    } catch (e) { /* ignore */ }
  }
}

module.exports = { FeatureManager, FRIENDLY_MOBS, itemTier, preferredToolKind };
