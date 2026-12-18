'use strict';
/**
 * printer.js 测试：寻路行走（mineflayer-pathfinder goto）与缺材料时去容器取料。
 * 用最小化的 mock bot，不连服务器。
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const { Vec3 } = require('vec3');
const {
  Printer, matchContainerType, normalizeContainers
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

function makeBot(opts = {}) {
  const world = new Map(Object.entries(opts.world || {}));
  const bot = {
    world,
    _items: (opts.items || []).map((it, i) => ({ ...it, slot: i })),
    _containers: opts.containers || {},
    _opened: 0,
    _window: null,
    heldItem: null,
    game: { gameMode: opts.gameMode || 'survival' },
    entity: {
      position: new Vec3(...(opts.start || [0, 64, 0])),
      height: 1.8
    },
    registry: { blocksByName: {}, itemsByName: {} },
    inventory: {
      items: () => bot._items,
      emptySlotCount: () => 36 - bot._items.length
    },
    blockAt(pos) {
      const p = pos.floored();
      const name = world.get(key(p)) || 'air';
      if (name === 'air') {
        return { name: 'air', position: p, boundingBox: 'empty', diggable: false, liquid: false };
      }
      return { name, position: p, boundingBox: 'block', diggable: true, liquid: false };
    },
    async equip(item) { bot.heldItem = item; },
    async placeBlock(refBlock, face) {
      const dst = refBlock.position.plus(face);
      assert.ok(bot.heldItem, 'placeBlock 需要手持物品');
      world.set(key(dst), String(bot.heldItem.name).replace(/^minecraft:/, ''));
    },
    async dig() {},
    canDigBlock: () => true,
    pathfinder: {
      gotoCalls: [],
      stopCalls: 0,
      setMovements() {},
      stop() { bot.pathfinder.stopCalls += 1; },
      async goto(goal) {
        bot.pathfinder.gotoCalls.push(goal);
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
  printer.opts = { askOnError: true, scaffold: false, ...opts };
  printer.running = true;
  printer.stats = { total: 1, processed: 0, placed: 0, skipped: 0, missing: 0, failed: 0 };
  printer._ctx = {
    reach: 4.2,
    breakExtra: true,
    autoPick: true,
    fillBlock: 'stone',
    fetch: opts.fetchFromContainers !== false,
    containers: normalizeContainers(opts.containers)
  };
  return { p: printer, events };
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
  // 走了两趟：去容器 + 回目标
  assert.equal(bot.pathfinder.gotoCalls.length, 2);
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
