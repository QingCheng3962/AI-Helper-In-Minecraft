'use strict';

const test = require('node:test');
const assert = require('node:assert');
const path = require('path');
const i18n = require(path.join(__dirname, '..', 'chat_i18n.js'));

test('join / leave translate to Chinese', () => {
  assert.strictEqual(
    i18n.translateSpecialMessage({ translate: 'multiplayer.player.joined', with: [{ text: 'Steve' }] }),
    'Steve加入了游戏');
  assert.strictEqual(
    i18n.translateSpecialMessage({ translate: 'multiplayer.player.left', with: ['Alex'] }),
    'Alex退出了游戏');
});

test('death message translates entity names', () => {
  const msg = {
    translate: 'death.attack.mob',
    with: [{ text: 'Steve' }, { translate: 'entity.minecraft.zombie' }],
  };
  assert.strictEqual(i18n.translateSpecialMessage(msg), 'Steve被僵尸杀死了');
});

test('advancement broadcast translates and title returns Chinese', () => {
  const msg = {
    translate: 'chat.type.advancement.task',
    with: [{ text: 'Steve' }, { translate: 'advancements.story.mine_stone.title', fallback: 'Stone Age' }],
  };
  assert.strictEqual(i18n.translateSpecialMessage(msg), 'Steve取得了进度石器时代');
  assert.strictEqual(
    i18n.translateAdvancementTitle({ translate: 'advancements.story.mine_stone.title', fallback: 'Stone Age' }),
    '石器时代');
});

test('nested extra advancement and unknown key fallback', () => {
  const msg = {
    text: '',
    extra: [{
      translate: 'chat.type.advancement.challenge',
      with: ['Alex', { translate: 'advancements.nether.all_effects.title', fallback: 'How Did We Get Here?' }],
    }],
  };
  assert.strictEqual(i18n.translateSpecialMessage(msg), 'Alex完成了挑战为什么会变成这样呢？');
  assert.strictEqual(i18n.translateSpecialMessage({ translate: 'chat.type.text', with: ['Steve', 'hi'] }), '');
  assert.strictEqual(i18n.translateAdvancementTitle({ translate: 'advancements.custom.unknown.title', fallback: 'Custom' }), 'Custom');
});
