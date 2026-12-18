'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { parseChat } = require('../chat_parse');

test('私聊：原版 [玩家 -> me] 及服务端写成机器人名的形式', () => {
    let c = parseChat('[Steve -> me] [Bot]坐标');
    assert.deepEqual(c, { player: 'Steve', content: '[Bot]坐标', isPrivate: true, guild: null });
    c = parseChat('[Alex -> AI_Bot] [Bot]开始自动钓鱼', 'AI_Bot');
    assert.equal(c.player, 'Alex');
    assert.equal(c.content, '[Bot]开始自动钓鱼');
    assert.equal(c.isPrivate, true);
    // 收件人不是自己 → 不当私聊
    assert.equal(parseChat('[Steve -> Alex] hi', 'AI_Bot'), null);
});

test('私聊：whispers to you / 悄悄地对你说 格式', () => {
    let c = parseChat('Steve whispers to you: [Bot]时间');
    assert.equal(c.player, 'Steve');
    assert.equal(c.content, '[Bot]时间');
    assert.equal(c.isPrivate, true);
    c = parseChat('Alex 悄悄地对你说：[Bot]坐标');
    assert.equal(c.player, 'Alex');
    assert.equal(c.content, '[Bot]坐标');
    assert.equal(c.isPrivate, true);
    c = parseChat('[Alex] 悄悄地对你说: hi');
    assert.equal(c.player, 'Alex');
    assert.equal(c.content, 'hi');
    assert.equal(c.isPrivate, true);
});

test('公屏格式保持原样', () => {
    let c = parseChat('<Steve> hello');
    assert.deepEqual(c, { player: 'Steve', content: 'hello', isPrivate: false, guild: null });
    c = parseChat('[工会]Alex » [Bot]坐标');
    assert.equal(c.player, 'Alex');
    assert.equal(c.content, '[Bot]坐标');
    assert.equal(c.isPrivate, false);
    assert.equal(c.guild, '工会');
    c = parseChat('[Steve] hi');
    assert.equal(c.player, 'Steve');
    assert.equal(c.isPrivate, false);
});
