'use strict';
/**
 * printer.js 测试：
 * - 寻路行走（mineflayer-pathfinder goto）与缺材料时去容器取料；
 * - 放置准度：视线遮挡过滤、按 block state 选参照面、潜行点交互方块、
 *   服务端拒绝后重试、放错方块挖掉重放、身体占住目标格时先挪开、多轮补放；
 * - 脚下自动补充（footFill / footCoord）。
 * 用最小化的 mock bot，不连服务器。
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const { Vec3 } = require('vec3');
const {
  Printer, matchContainerType, normalizeContainers, stripNs
} = require('../printer');

const key = (p) => {
  const v = new Vec3(Math.floor(p.x), Math.floor(p.y), Math.floor(p.z));
  return `${v.x},${v.y},${v.z}`;
};

class GoalNear {
  constructor(x, y, z, range) { this.x = x; this.y = y; this.z = z; this.range = range; }
}
class Movements {
  constructor(bot) { this.bot = bot; }
}
const pack = { goals: { GoalNear }, Movements };

function yawToFacing(yaw) {
  const dirs = [['south', 0], ['west', 90], ['north', 180], ['east', -90]];
  let best = 'south';
  let bestDiff = Infinity;
  for (const [name, deg] of dirs) {
    const diff = Math.abs(((yaw - deg) % 360 + 540) % 360 - 180);
    if (diff < bestDiff) { bestDiff = diff; best = name; }
  }
  return best;
}

function makeBot(opts = {}) {
  const world = new Map(Object.entries(opts.world || {}));
  const propsMap = new Map();
  for (const [k, v] of Object.entries(opts.props || {})) propsMap.set(k, v);
  const nameIds = {};
  const typeOf = (n) => {
    if (!n || n === 'air') return 0;
    if (!Object.prototype.hasOwnProperty.call(nameIds, n)) {
      nameIds[n] = Object.keys(nameIds).length + 1;
    }
    return nameIds[n];
  };
  const bot = {
    world,
    propsMap,
    _items: (opts.items || []).map((it, i) => ({ ...it, slot: it.slot != null ? it.slot : i })),
    _containers: opts.containers || {},
    _opened: 0,
    _window: null,
    _placeCalls: 0,
    _digCalls: 0,
    _gotoCalls: [],
    _control: {},
    _controlLog: [],
    _lookYaw: 0,
    _lookTarget: null,
    _sneakDuringPlace: null,
    _failPlaces: opts.failPlaces || 0,
    _noChange: !!opts.noChange,
    _wrongOnce: opts.wrongOnce || null,
    heldItem: null,
    game: { gameMode: opts.gameMode || 'survival' },
    entity: {
      position: new Vec3(...(opts.start || [0, 64, 0])),
      height: 1.8,
      onGround: true
    },
    registry: { blocksByName: {}, itemsByName: {} },
    inventory: {
      items: () => bot._items,
      emptySlotCount: () => 36 - bot._items.length
    },
    blockAt(pos) {
      const p = pos.floored();
      const k = key(p);
      const name = world.get(k) || 'air';
      const props = propsMap.get(k) || {};
      if (name === 'air') {
        return {
          name: 'air', type: 0, position: p, boundingBox: 'empty',
          diggable: false, liquid: false, getProperties: () => ({})
        };
      }
      return {
        name, type: typeOf(name), position: p, boundingBox: 'block',
        diggable: true, liquid: name === 'water' || name === 'lava',
        getProperties: () => ({ ...props })
      };
    },
    async lookAt(point) {
      bot._lookTarget = point;
      const p = bot.entity.position;
      const dx = point.x - p.x;
      const dz = point.z - p.z;
      if (Math.abs(dx) > 1e-6 || Math.abs(dz) > 1e-6) {
        bot._lookYaw = Math.atan2(-dx, dz) * 180 / Math.PI;
      }
      return Promise.resolve();
    },
    setControlState(state, val) {
      bot._control[state] = !!val;
      bot._controlLog.push([state, !!val]);
    },
    clearControlStates() { bot._control = {}; },
    async equip(item) { bot.heldItem = item; },
    canDigBlock: () => true,
    async dig(block) {
      bot._digCalls += 1;
      const k = key(block.position);
      world.delete(k);
      propsMap.delete(k);
    },
    pathfinder: {
      gotoCalls: [],
      stopCalls: 0,
      setMovements() {},
      stop() { bot.pathfinder.stopCalls += 1; },
      async goto(goal) {
        bot.pathfinder.gotoCalls.push(goal);
        bot._gotoCalls.push(goal);
        bot.entity.position = new Vec3(goal.x, goal.y, goal.z);
      }
    },
    async openContainer(block) {
      const k = key(block.position);
      bot._opened += 1;
      const slots = bot._containers[k] || [];
      while (slots.length < 27) slots.push(null);
      const win = { slots, inventoryStart: 27, inventoryEnd: 63, _key: k };
      bot._window = win;
      return win;
    },
    async clickWindow(slot, button, mode) {
      const win = bot._window;
      if (!win) return;
      const it = win.slots[slot];
      if (!it) return;
      if (mode === 1) { // shift 点击：整组拿进背包
        bot._items.push({ name: it.name, count: it.count, slot: bot._items.length });
        win.slots[slot] = null;
      }
    },
    async closeWindow() { bot._window = null; }
  };

  function doPlace(refBlock, face, options) {
    bot._placeCalls += 1;
    bot._sneakDuringPlace = !!bot._control.sneak;
    if (bot._failPlaces > 0) {
      bot._failPlaces -= 1;
      throw new Error('server rejected placement');
    }
    if (bot._noChange) return;
    assert.ok(bot.heldItem, 'placeBlock 需要手持物品');
    const refPos = refBlock.position.floored();
    const refKey = key(refPos);
    const dst = refPos.plus(face);
    const k = key(dst);
    const held = stripNs(bot.heldItem.name);
    const delta = options && options.delta;
    const prev = world.get(k) || 'air';
    // 双台阶：点已放半砖的顶面 → 合并成双层（服务端改的是参照方块自身）
    if (/_slab$/.test(held) && (world.get(refKey) || '') === held) {
      propsMap.set(refKey, { ...(propsMap.get(refKey) || {}), type: 'double' });
      return;
    }
    let name = held;
    let props = {};
    if (/_stairs$/.test(name)) {
      props.half = face.y === 1 ? 'bottom' : face.y === -1 ? 'top'
        : (delta && delta.y > 0.5 ? 'top' : 'bottom');
      props.facing = yawToFacing(bot._lookYaw);
    } else if (/_slab$/.test(name)) {
      const half = face.y === 1 ? 'bottom' : face.y === -1 ? 'top'
        : (delta && delta.y > 0.5 ? 'top' : 'bottom');
      props.type = prev === name ? 'double' : half;
    } else if (/(_log|_wood|_pillar)$/.test(name)) {
      props.axis = face.x !== 0 ? 'x' : face.z !== 0 ? 'z' : 'y';
    }
    if (bot._wrongOnce) {
      name = bot._wrongOnce;
      bot._wrongOnce = null;
      props = {};
    }
    world.set(k, name);
    propsMap.set(k, props);
  }

  // 模拟 mineflayer 4.x：_genericPlace（带 delta/forceLook 选项），placeBlock 作为兼容入口
  bot._genericPlace = async (block, face, options) => { doPlace(block, face, options || null); };
  bot.placeBlock = async (refBlock, face) => { doPlace(refBlock, face, null); };
  return bot;
}

function setupPrinter(bot, opts = {}) {
  const events = [];
  let printer = null;
  printer = new Printer(bot, {
    log: () => {},
    emit: (e) => {
      events.push(e);
      if (e && e.event === 'printerAsk' && opts.autoSkip !== false && printer) printer.answer(true);
    },
    pathfinder: opts.noPathfinder ? null : pack
  });
  printer.mode = 'print';
  printer.opts = {
    askOnError: true, scaffold: false, autoReposition: false, ...opts
  };
  printer.running = true;
  printer.stats = { total: 1, processed: 0, placed: 0, skipped: 0, missing: 0, failed: 0 };
  printer._ctx = {
    reach: 4.2,
    breakExtra: true,
    autoPick: true,
    fillBlock: 'stone',
    fetch: opts.fetchFromContainers !== false,
    containers: normalizeContainers(opts.containers),
    footFill: !!opts.footFill,
    footBlock: opts.footBlock || '',
    footCoord: opts.footCoord || '',
    ackTimeoutMs: opts.ackTimeoutMs || 200
  };
  return { p: printer, events, bot };
}

test('容器区域规范化与类型匹配', () => {
  const r = normalizeContainers({
    min: { x: 10.2, y: 64, z: -3 }, max: { x: 1, y: 70, z: 5 }, type: 'barrel'
  });
  assert.deepEqual(r, {
    min: { x: 1, y: 64, z: -3 }, max: { x: 10, y: 70, z: 5 }, type: 'barrel'
  });
  assert.equal(normalizeContainers(null), null);
  assert.equal(matchContainerType('chest', 'chest'), true);
  assert.equal(matchContainerType('trapped_chest', 'chest'), true);
  assert.equal(matchContainerType('white_shulker_box', 'shulker_box'), true);
  assert.equal(matchContainerType('barrel', 'chest'), false);
  assert.equal(matchContainerType('barrel', 'all'), true);
});

test('_reachTarget 用 mineflayer-pathfinder 寻路走到目标旁', async () => {
  const bot = makeBot({ start: [20, 64, 20] });
  const { p } = setupPrinter(bot);
  const ok = await p._reachTarget(new Vec3(0, 64, 0));
  assert.equal(ok, true);
  assert.equal(bot.pathfinder.gotoCalls.length, 1);
  const g = bot.pathfinder.gotoCalls[0];
  assert.equal(g.x, 0);
  assert.equal(g.y, 64);
  assert.equal(g.z, 0);
  assert.equal(g.range, 2); // reach 4.2 → 站到 2 格内
  assert.equal(bot.entity.position.x, 0);
  assert.equal(bot.entity.position.z, 0);
});

test('没有 pathfinder 且不搭方块时走不到目标', async () => {
  const bot = makeBot({ start: [20, 64, 20] });
  const { p } = setupPrinter(bot, { noPathfinder: true });
  const ok = await p._reachTarget(new Vec3(0, 64, 0));
  assert.equal(ok, false);
});

test('背包缺材料：寻路去容器取出方块，再走回目标位置放好', async () => {
  const bot = makeBot({
    world: { '0,64,0': 'dirt', '5,65,5': 'chest' },
    start: [2, 65, 2],
    containers: {
      '5,65,5': [{ name: 'stone', count: 10, slot: 0 }]
    }
  });
  const { p } = setupPrinter(bot, {
    containers: { min: { x: 4, y: 64, z: 4 }, max: { x: 6, y: 66, z: 6 }, type: 'chest' }
  });
  await p._handlePrint(new Vec3(0, 65, 0), 'stone');
  assert.equal(bot._opened, 1, '应该打开过容器');
  assert.equal(bot._items.length, 1, '应该把石头拿进背包');
  assert.equal(bot._items[0].name, 'stone');
  assert.equal(bot.world.get('0,65,0'), 'stone', '目标位置应被放上石头');
  assert.equal(p.stats.placed, 1);
  assert.equal(p.stats.missing, 0);
  assert.equal(p.stats.failed, 0);
  // 至少两趟：去容器 + 回目标（mock 会把机器人放到目标格上，可能再多一趟挪开身体）
  const gotos = bot.pathfinder.gotoCalls;
  assert.ok(gotos.length >= 2, '至少要走到容器再走回来');
  assert.deepEqual([gotos[0].x, gotos[0].y, gotos[0].z], [5, 65, 5]);
  assert.deepEqual([gotos[1].x, gotos[1].y, gotos[1].z], [0, 65, 0]);
});

test('背包已有材料时直接放置，不打开容器', async () => {
  const bot = makeBot({
    world: { '0,64,0': 'dirt' },
    start: [1, 65, 1],
    items: [{ name: 'stone', count: 3 }],
    containers: { '5,65,5': [{ name: 'stone', count: 10 }] }
  });
  const { p } = setupPrinter(bot, {
    containers: { min: { x: 4, y: 64, z: 4 }, max: { x: 6, y: 66, z: 6 }, type: 'chest' }
  });
  await p._handlePrint(new Vec3(0, 65, 0), 'stone');
  assert.equal(bot._opened, 0);
  assert.equal(p.stats.placed, 1);
  assert.equal(bot.world.get('0,65,0'), 'stone');
});

test('背包和容器里都没有：记缺材料并弹窗询问（printerAsk）', async () => {
  const bot = makeBot({
    world: { '0,64,0': 'dirt', '5,65,5': 'chest' },
    start: [1, 65, 1],
    containers: {
      '5,65,5': [{ name: 'dirt', count: 5 }]
    }
  });
  const { p, events } = setupPrinter(bot, {
    containers: { min: { x: 4, y: 64, z: 4 }, max: { x: 6, y: 66, z: 6 }, type: 'chest' }
  });
  await p._handlePrint(new Vec3(0, 65, 0), 'stone');
  assert.equal(bot._opened, 1);
  assert.equal(p.stats.placed, 0);
  assert.equal(p.stats.missing, 1);
  const ask = events.find((e) => e.event === 'printerAsk');
  assert.ok(ask, '应发出 printerAsk 弹窗事件');
  assert.equal(ask.name, 'stone');
  assert.match(ask.reason, /都没有/);
});

test('关闭「去容器取材料」时不去容器，直接扣缺材料', async () => {
  const bot = makeBot({
    world: { '0,64,0': 'dirt' },
    start: [1, 65, 1],
    containers: { '5,65,5': [{ name: 'stone', count: 10 }] }
  });
  const { p, events } = setupPrinter(bot, {
    fetchFromContainers: false,
    containers: { min: { x: 4, y: 64, z: 4 }, max: { x: 6, y: 66, z: 6 }, type: 'chest' }
  });
  await p._handlePrint(new Vec3(0, 65, 0), 'stone');
  assert.equal(bot._opened, 0);
  assert.equal(p.stats.missing, 1);
  const ask = events.find((e) => e.event === 'printerAsk');
  assert.ok(ask);
  assert.match(ask.reason, /未开启/);
});

// ----------------------------------------------------------------------
// 放置准度
// ----------------------------------------------------------------------
test('参照方块被别的方块挡住视线时不选它（避免点到墙上放歪）', () => {
  const bot = makeBot({
    world: { '0,64,0': 'dirt', '0,65,2': 'stone' },
    start: [0, 65, 5],
    items: [{ name: 'stone', count: 4 }]
  });
  const { p } = setupPrinter(bot);
  const pos = new Vec3(0, 65, 0);
  // (0,65,2) 挡在眼睛和 (0,64,0) 顶面之间 → 唯一的参照被挡住
  assert.equal(p._findReferences(pos, 'stone', null).length, 0);
  // 拿掉遮挡后重新可见
  bot.world.delete('0,65,2');
  const refs = p._findReferences(pos, 'stone', null);
  assert.equal(refs.length, 1);
  assert.equal(refs[0].face.y, 1);
  assert.equal(refs[0].block.position.y, 64);
});

test('上半砖：只点下方块的下面 / 侧面偏上（不会放成下半砖）', () => {
  const bot = makeBot({
    world: { '0,64,0': 'dirt', '0,66,0': 'dirt', '1,65,0': 'dirt' },
    start: [1, 65, 3],
    items: [{ name: 'oak_slab', count: 2 }]
  });
  const { p } = setupPrinter(bot);
  const refs = p._findReferences(new Vec3(0, 65, 0), 'oak_slab', { type: 'top' });
  assert.ok(refs.length >= 2);
  for (const r of refs) {
    assert.ok(r.face.y !== 1, '不能点下方方块的顶面');
    if (r.face.y === 0) assert.ok(r.delta.y > 0.5, '侧面要偏上点');
  }
  assert.equal(refs[0].face.x, -1); // 侧面优先于正上方块的底面
  assert.equal(refs[0].delta.y, 0.75);
  assert.equal(refs[0].block.position.x, 1);
});

test('楼梯按投影朝向与上下半放置（侧面偏下 + 视线朝向决定 facing）', async () => {
  const bot = makeBot({
    world: { '0,64,0': 'dirt' },
    start: [0, 65, 3], // 站在南边往北看 → facing=north
    items: [{ name: 'oak_stairs', count: 2 }]
  });
  const { p } = setupPrinter(bot);
  const pos = new Vec3(0, 65, 0);
  await p._handlePrint(pos, 'oak_stairs', { facing: 'north', half: 'bottom' });
  assert.equal(p.stats.placed, 1, '应放上楼梯');
  assert.equal(p.stats.failed, 0);
  const props = bot.propsMap.get('0,65,0');
  assert.deepEqual(props, { half: 'bottom', facing: 'north' });
});

test('原木轴向：axis=x 只点东西两侧的面', async () => {
  const bot = makeBot({
    world: { '1,65,0': 'oak_planks' },
    start: [0, 65, 3],
    items: [{ name: 'oak_log', count: 2 }]
  });
  const { p } = setupPrinter(bot);
  const refs = p._findReferences(new Vec3(0, 65, 0), 'oak_log', { axis: 'x' });
  assert.equal(refs.length, 1);
  assert.equal(refs[0].face.x, -1);
  await p._handlePrint(new Vec3(0, 65, 0), 'oak_log', { axis: 'x' });
  assert.equal(p.stats.placed, 1);
  assert.deepEqual(bot.propsMap.get('0,65,0'), { axis: 'x' });
});

test('点箱子等交互方块旁边的面时自动潜行，放完恢复', async () => {
  const bot = makeBot({
    world: { '0,64,0': 'chest' },
    start: [1, 65, 1],
    items: [{ name: 'stone', count: 2 }]
  });
  const { p } = setupPrinter(bot);
  await p._handlePrint(new Vec3(0, 65, 0), 'stone');
  assert.equal(p.stats.placed, 1);
  assert.equal(bot._sneakDuringPlace, true, '放的时候应处于潜行状态');
  assert.equal(bot._control.sneak, false, '放完应取消潜行');
});

test('服务端第一次拒绝放置：站稳重试后放好，不弹窗', async () => {
  const bot = makeBot({
    world: { '0,64,0': 'dirt' },
    start: [1, 65, 1],
    items: [{ name: 'stone', count: 2 }],
    failPlaces: 1
  });
  const { p, events } = setupPrinter(bot);
  await p._handlePrint(new Vec3(0, 65, 0), 'stone');
  assert.equal(p.stats.placed, 1);
  assert.equal(p.stats.failed, 0);
  assert.equal(bot._placeCalls, 2);
  assert.equal(events.filter((e) => e.event === 'printerAsk').length, 0);
  assert.equal(bot.world.get('0,65,0'), 'stone');
});

test('放错方块（目标格出现了别的方块）：挖掉后换参照重放成功', async () => {
  const bot = makeBot({
    world: { '0,64,0': 'dirt' },
    start: [1, 65, 1],
    items: [{ name: 'stone', count: 2 }],
    wrongOnce: 'dirt'
  });
  const { p, events } = setupPrinter(bot);
  await p._handlePrint(new Vec3(0, 65, 0), 'stone');
  assert.equal(p.stats.placed, 1);
  assert.equal(p.stats.failed, 0);
  assert.ok(bot._digCalls >= 1, '错误方块应被挖掉');
  assert.equal(bot.world.get('0,65,0'), 'stone');
  assert.equal(events.filter((e) => e.event === 'printerAsk').length, 0);
});

test('目标格在机器人脚下/身体里：先走到旁边再放', async () => {
  const bot = makeBot({
    world: { '0,64,0': 'dirt' },
    start: [0, 65, 0], // 机器人正好站在目标格
    items: [{ name: 'stone', count: 2 }]
  });
  const { p } = setupPrinter(bot);
  await p._handlePrint(new Vec3(0, 65, 0), 'stone');
  assert.equal(p.stats.placed, 1);
  assert.equal(bot.world.get('0,65,0'), 'stone');
  assert.ok(bot._gotoCalls.length >= 1, '应先挪开身体');
});

test('多轮补放：这一轮没有参照的方块留到下一轮补上（不留洞）', async () => {
  const bot = makeBot({
    world: { '0,64,0': 'dirt' },
    start: [1, 65, 1],
    items: [{ name: 'stone', count: 10 }]
  });
  const events = [];
  let finish = null;
  const resultP = new Promise((resolve) => { finish = resolve; });
  const printer = new Printer(bot, {
    log: () => {},
    emit: (e) => {
      events.push(e);
      if (e && e.event === 'printerAsk') printer.answer(true);
      if (e && e.event === 'printerResult') finish(e);
    },
    pathfinder: pack
  });
  printer.start({
    mode: 'print',
    blocks: [
      { x: 0, y: 66, z: 0, name: 'stone' }, // 先处理：下面还是空气，没有参照
      { x: 0, y: 65, z: 0, name: 'stone' }  // 后处理：放在 (0,64,0) 泥土上
    ],
    opts: {
      iteration: 'top_down', scaffold: false, autoReposition: false,
      askOnError: true, breakExtra: true, intervalMs: 0, ackTimeoutMs: 200,
      footFill: false, fetchFromContainers: false
    }
  });
  const result = await resultP;
  assert.equal(result.ok, true);
  assert.equal(result.placed, 2);
  assert.equal(result.failed, 0);
  assert.equal(bot.world.get('0,65,0'), 'stone');
  assert.equal(bot.world.get('0,66,0'), 'stone');
});

// ----------------------------------------------------------------------
// 脚下自动补充
// ----------------------------------------------------------------------
test('脚下悬空时自动垫方块并记入脚手架，结束后拆除', async () => {
  const bot = makeBot({
    world: { '1,64,2': 'dirt' },
    start: [2, 65, 2],
    items: [{ name: 'cobblestone', count: 8 }]
  });
  const { p } = setupPrinter(bot, { footFill: true });
  await p._ensureFootSupport();
  assert.equal(bot.world.get('2,64,2'), 'cobblestone');
  assert.deepEqual(p._scaffold, [{ x: 2, y: 64, z: 2 }]);
  assert.equal(p._scaffoldNames.get('2,64,2'), 'cobblestone');
  // 收尾拆除（不在投影范围内）
  p._targetSet = new Set();
  await p._cleanupScaffold();
  assert.equal(bot.world.get('2,64,2'), undefined);
});

test('投影范围内的脚下垫块不算脚手架（收尾不会拆掉）', async () => {
  const bot = makeBot({
    world: { '1,64,2': 'dirt' },
    start: [2, 65, 2],
    items: [{ name: 'cobblestone', count: 8 }]
  });
  const { p } = setupPrinter(bot, { footFill: true });
  await p._ensureFootSupport();
  p._targetSet = new Set(['2,64,2']);
  await p._cleanupScaffold();
  assert.equal(bot.world.get('2,64,2'), 'cobblestone');
});

test('脚下补充坐标：先走到该坐标，再在正下方垫方块', async () => {
  const bot = makeBot({
    world: { '5,64,4': 'dirt' },
    start: [2, 65, 2],
    items: [{ name: 'stone', count: 8 }]
  });
  const { p } = setupPrinter(bot, { footFill: true, footCoord: '4,65,4' });
  await p._prepareFootCoord();
  assert.equal(bot.entity.position.x, 4);
  assert.equal(bot.entity.position.y, 65);
  assert.equal(bot.entity.position.z, 4);
  assert.equal(bot.world.get('4,64,4'), 'stone');
  assert.deepEqual(p._scaffold, [{ x: 4, y: 64, z: 4 }]);
});

test('脚下方块配置优先用指定方块名', async () => {
  const bot = makeBot({
    world: { '1,64,2': 'dirt' },
    start: [2, 65, 2],
    items: [{ name: 'stone', count: 9 }, { name: 'dirt', count: 3 }]
  });
  const { p } = setupPrinter(bot, { footFill: true, footBlock: 'dirt' });
  await p._ensureFootSupport();
  assert.equal(bot.world.get('2,64,2'), 'dirt');
});
