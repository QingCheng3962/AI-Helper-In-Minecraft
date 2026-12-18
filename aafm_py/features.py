# -*- coding: utf-8 -*-
"""扩展功能（v0.4.3）：参考 Mod 移植到无头机器人的功能注册表与配置模型。

参考 Mod 都是客户端 Fabric Mod（Tweakeroo / TweakerMore / MiniHUD / Chat Heads /
XPlus-AutoFish / Litematica Printer），纯渲染/鼠标键盘类功能（灵魂出窍、伽马覆写、
禁用雾/实体渲染、缩放等）在无头机器人上没有意义，因此这里只登记「行为/操作」类功能：

- 自动钓鱼（XPlus-AutoFish）
- 投影打印（Litematica Printer，仅 GUI 操作）
- MiniHUD 汇报（[Bot]坐标 / [Bot]史莱姆区块 / [Bot]时间）
- 聊天记录头像（Chat Heads，聊天记录网页）
- Tweakeroo 行为移植（连点/按住/周期攻击与使用、自动工具/武器、补货、鞘翅烟花……）
- TweakerMore 行为移植（自动重生、安全挂机、容器清理/填充/放回、投影选方块）

GUI（tkinter / CustomTkinter）与控制器都从这里取定义与默认值，保证开关与参数一致。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# 界面上的分组顺序
GROUP_ORDER: Tuple[str, ...] = (
    '自动钓鱼',
    '投影打印',
    '容器区域',
    'MiniHUD 汇报',
    '聊天记录',
    'Tweakeroo 移植',
    'TweakerMore 移植',
)


@dataclass(frozen=True)
class FeatureParam:
    """一个功能参数的定义（GUI 弹窗按 kind 生成对应控件）。"""

    key: str
    label: str
    kind: str = 'str'          # int | float | str | bool | choice | file
    default: Any = ''
    choices: Tuple[str, ...] = ()
    hint: str = ''
    minimum: Optional[float] = None
    maximum: Optional[float] = None


@dataclass(frozen=True)
class FeatureDef:
    """一个扩展功能的定义。"""

    id: str
    group: str
    name: str
    desc: str = ''
    params: Tuple[FeatureParam, ...] = ()
    chat: str = ''             # 聊天命令示例（纯 GUI 功能留空）
    default_enabled: bool = False  # 没保存过配置时的默认开关


def _p(key: str, label: str, kind: str = 'str', default: Any = '',
       choices: Tuple[str, ...] = (), hint: str = '',
       minimum: Optional[float] = None, maximum: Optional[float] = None) -> FeatureParam:
    return FeatureParam(key=key, label=label, kind=kind, default=default,
                        choices=choices, hint=hint,
                        minimum=minimum, maximum=maximum)


FEATURES: Tuple[FeatureDef, ...] = (
    # ------------------------------------------------------------------
    # 自动钓鱼（XPlus-AutoFish）
    # ------------------------------------------------------------------
    FeatureDef(
        id='autofish', group='自动钓鱼', name='自动钓鱼',
        desc='监听钓鱼浮标，鱼上钩自动收杆并重抛；需手持钓鱼竿。',
        chat='[Bot]开始自动钓鱼 / [Bot]关闭自动钓鱼',
        params=(
            _p('reelDelayMs', '收杆延迟(毫秒)', 'int', 150, minimum=0, maximum=5000),
            _p('recastDelayMs', '重抛延迟(毫秒)', 'int', 900, minimum=0, maximum=10000),
            _p('timeoutSeconds', '超时重抛(秒，0=关)', 'int', 45, minimum=0, maximum=600),
            _p('autoEquipRod', '自动手持钓鱼竿', 'bool', True),
        ),
    ),
    # ------------------------------------------------------------------
    # 投影打印（Litematica Printer）——仅 GUI 操作
    # ------------------------------------------------------------------
    FeatureDef(
        id='printer', group='投影打印', name='投影打印（Litematica）',
        desc='在「配置」里选择 .litematic 投影文件、填写加载坐标与旋转，按工作模式用 '
             'mineflayer 自动处理：打印（按投影放置/挖掉错误方块）、挖掘（挖掉选区方块）、'
             '填充（用指定方块填满选区）、排流体（清除选区内的水/岩浆）。'
             '创造模式会自动飞过去直接放；生存模式用 mineflayer-pathfinder 寻路走到目标旁，'
             '背包缺材料时会自己去「容器区域」配置的容器里取，够不到会搭方块过去、结束后拆除。'
             '放置时会站稳、按投影朝向/半砖选参照面、等服务器确认后校验位置，放不准的会自动重试；'
             '脚下方块可自动补充（悬空时垫一块，可填一个脚下补充坐标）。只能 GUI 控制。',
        params=(
            _p('file', '投影文件(.litematic)', 'file', '', hint='在弹窗里点「选择文件…」'),
            _p('x', '加载坐标 X', 'float', 0.0),
            _p('y', '加载坐标 Y', 'float', 64.0),
            _p('z', '加载坐标 Z', 'float', 0.0),
            _p('rotation', '旋转（顺时针）', 'choice', '0', choices=('0', '90', '180', '270')),
            _p('mode', '工作模式', 'choice', 'print',
               choices=('print', 'mine', 'fill', 'fluid'),
               hint='print=打印(按投影放置)｜mine=挖掘(挖掉选区方块)｜'
                    'fill=填充(用指定方块填满选区)｜fluid=排流体(清除水/岩浆)'),
            _p('fillBlock', '填充方块名（fill 模式用）', 'str', 'stone',
               hint='例如 stone / cobblestone / water / lava / glass'),
            _p('iteration', '迭代顺序', 'choice', 'bottom_up',
               choices=('bottom_up', 'top_down', 'left_right', 'right_left',
                        'front_back', 'back_front', 'nearest'),
               hint='bottom_up=从下往上｜top_down=从上到下｜left_right=从左到右｜'
                    'right_left=从右到左｜front_back=从前到后｜back_front=从后到前｜nearest=由近到远'),
            _p('creativeMode', '模式判断', 'choice', 'auto', choices=('auto', 'creative', 'survival'),
               hint='auto=按机器人当前游戏模式自动判断｜creative=强制按创造处理｜survival=强制按生存处理'),
            _p('scaffold', '生存模式搭方块过去并拆除', 'bool', True),
            _p('scaffoldBlock', '搭路方块名（留空=自动挑背包方块）', 'str', ''),
            _p('footFill', '生存模式自动补充机器人脚下的方块', 'bool', True,
               hint='机器人脚下悬空时自动在正下方垫一块（用「脚下补充方块」或背包里的方块），'
                    '打印结束自动拆除；投影范围内的方块保留'),
            _p('footBlock', '脚下补充方块名（留空=自动挑背包方块）', 'str', '',
               hint='例如 cobblestone / dirt；留空时自动挑背包里数量最多的方块'),
            _p('footCoord', '脚下方块补充坐标（x,y,z；留空=跟随机器人当前位置）', 'str', '',
               hint='填 X,Y,Z（机器人站立位置）：开始打印前先走到这个坐标，并在它正下方自动补一块支撑方块；'
                    '留空则只在打印过程中脚下悬空时自动垫。'),
            _p('fetchFromContainers', '背包缺材料时去「容器区域」的容器里取', 'bool', True,
               hint='复用「容器区域」功能里填的起止坐标与容器类型：走到容器旁打开，'
                    '取出所需方块再回来继续放；容器里也没有时弹窗询问是否跳过'),
            _p('askOnError', '遇到错误方块时在 GUI 弹窗询问是否跳过', 'bool', True),
            _p('breakExtra', '打印时自动挖掉多余方块', 'bool', True),
            _p('intervalMs', '每块间隔(毫秒)', 'int', 120, minimum=0, maximum=5000),
            _p('reach', '交互距离(格)', 'float', 4.2, minimum=1.0, maximum=6.0),
        ),
    ),
    # ------------------------------------------------------------------
    # 容器区域（自动拿取 + 补充物品）
    # ------------------------------------------------------------------
    FeatureDef(
        id='container_area', group='容器区域', name='容器区域（自动拿取 / 补充物品）',
        desc='在起止坐标组成的区域内自动寻找所选类型的容器，循环执行：'
             '把容器里匹配「拿取物品」的物品拿进背包，把背包里匹配「补充物品」的物品放进容器。',
        params=(
            _p('x1', '起点 X', 'float', 0.0),
            _p('y1', '起点 Y', 'float', 64.0),
            _p('z1', '起点 Z', 'float', 0.0),
            _p('x2', '终点 X', 'float', 0.0),
            _p('y2', '终点 Y', 'float', 64.0),
            _p('z2', '终点 Z', 'float', 0.0),
            _p('containerType', '容器类型', 'choice', 'chest',
               choices=('chest', 'barrel', 'shulker_box', 'ender_chest', 'hopper', 'all'),
               hint='chest=箱子(含陷阱箱)｜barrel=木桶｜shulker_box=潜影盒(各颜色)｜'
                    'ender_chest=末影箱｜hopper=漏斗｜all=全部常见容器'),
            _p('takeItems', '拿取物品（逗号分隔，留空=容器内全部）', 'str', '',
               hint='例如 diamond,iron_ingot；留空表示把容器里的东西都拿走'),
            _p('putItems', '补充/放入物品（逗号分隔，留空=不放入）', 'str', '',
               hint='例如 cobblestone,dirt；背包里这些物品会被放进容器'),
            _p('intervalSeconds', '循环间隔(秒)', 'int', 30, minimum=5, maximum=3600),
            _p('closeAfter', '处理完自动关界面', 'bool', True),
        ),
    ),
    # ------------------------------------------------------------------
    # MiniHUD 汇报
    # ------------------------------------------------------------------
    FeatureDef(
        id='hud_coords', group='MiniHUD 汇报', name='坐标汇报',
        desc='汇报当前维度与坐标。占位符：{dimension} {x} {y} {z} {facing}',
        chat='[Bot]坐标',
        params=(
            _p('template', '回复模板', 'str',
               '【坐标】维度 {dimension}｜X {x} Y {y} Z {z}｜朝向 {facing}'),
        ),
    ),
    FeatureDef(
        id='hud_slime', group='MiniHUD 汇报', name='史莱姆区块汇报',
        desc='汇报以当前区块为圆心、指定半径内的史莱姆区块（需要世界种子；'
             '服务端不发送种子时请手动填写，可在游戏里用 /seed 或问服主）。',
        chat='[Bot]史莱姆区块',
        params=(
            _p('radius', '半径（区块）', 'int', 10, minimum=1, maximum=50),
            _p('seed', '世界种子（留空=尝试自动获取）', 'str', ''),
            _p('template', '回复模板', 'str',
               '【史莱姆区块】{dimension} 以当前区块 ({cx},{cz}) 为圆心，'
               '半径 {radius} 区块内共 {count} 个：{chunks}'),
        ),
    ),
    FeatureDef(
        id='hud_time', group='MiniHUD 汇报', name='时间汇报',
        desc='汇报游戏时间（第几天 + 游戏内时刻）与本机系统时间。'
             '占位符：{day} {daytime} {phase} {now}',
        chat='[Bot]时间',
        params=(
            _p('template', '回复模板', 'str',
               '【时间】游戏时间 {daytime}（第 {day} 天，{phase}）｜现实时间 {now}'),
        ),
    ),
    # ------------------------------------------------------------------
    # 聊天记录头像（Chat Heads）
    # ------------------------------------------------------------------
    FeatureDef(
        id='chat_heads', group='聊天记录', name='聊天记录玩家头像',
        desc='像 Chat Heads mod 那样，在聊天记录网页（/chat）每条玩家消息前显示玩家的头：'
             '用玩家名去皮肤站查皮肤，裁 8×8 的脸并叠上帽子/外层；'
             '查不到皮肤的玩家显示默认头像。默认开启。',
        default_enabled=True,
        params=(
            _p('skin_api', '皮肤站 API（Yggdrasil）', 'str',
               'https://littleskin.cn/api/yggdrasil',
               hint='按玩家名查皮肤的皮肤站 API 根地址（LittleSkin 等 Yggdrasil 兼容站）'),
            _p('url_template', '外部头像地址模板（留空=内置裁皮肤）', 'str', '',
               hint='留空就按 Chat Heads 方式用玩家皮肤裁脸；填了则改用外部地址，'
                    '{player} 为玩家名、{size} 为尺寸'),
        ),
    ),
    # ------------------------------------------------------------------
    # Tweakeroo 行为移植
    # ------------------------------------------------------------------
    FeatureDef(
        id='fast_attack', group='Tweakeroo 移植', name='快速左键（自动连点攻击）',
        desc='按设定间隔自动攻击视线内最近的敌对生物（Tweakeroo: tweakFastLeftClick）。',
        params=(
            _p('intervalMs', '间隔(毫秒)', 'int', 100, minimum=50, maximum=5000),
            _p('range', '攻击距离(格)', 'float', 4.0, minimum=1.0, maximum=6.0),
            _p('includePlayers', '把其他玩家也当目标', 'bool', False),
        ),
    ),
    FeatureDef(
        id='hold_attack', group='Tweakeroo 移植', name='持续攻击（按住左键）',
        desc='持续攻击视线内最近的敌对生物（Tweakeroo: tweakHoldAttack）。',
        params=(
            _p('range', '攻击距离(格)', 'float', 4.0, minimum=1.0, maximum=6.0),
            _p('includePlayers', '把其他玩家也当目标', 'bool', False),
        ),
    ),
    FeatureDef(
        id='periodic_attack', group='Tweakeroo 移植', name='周期攻击',
        desc='每隔一段时间攻击一次最近的敌对生物（Tweakeroo: tweakPeriodicAttack）。',
        params=(
            _p('intervalMs', '周期间隔(毫秒)', 'int', 1000, minimum=100, maximum=60000),
            _p('range', '攻击距离(格)', 'float', 4.0, minimum=1.0, maximum=6.0),
            _p('includePlayers', '把其他玩家也当目标', 'bool', False),
        ),
    ),
    FeatureDef(
        id='fast_use', group='Tweakeroo 移植', name='快速右键（自动使用/放置）',
        desc='按设定间隔自动右键：看向方块则交互/放置，否则使用手持物品'
             '（Tweakeroo: tweakFastRightClick）。',
        params=(
            _p('intervalMs', '间隔(毫秒)', 'int', 100, minimum=50, maximum=5000),
        ),
    ),
    FeatureDef(
        id='hold_use', group='Tweakeroo 移植', name='持续使用（按住右键）',
        desc='持续右键使用手持物品或交互方块（Tweakeroo: tweakHoldUse）。',
        params=(
            _p('intervalMs', '间隔(毫秒)', 'int', 250, minimum=50, maximum=5000),
        ),
    ),
    FeatureDef(
        id='periodic_use', group='Tweakeroo 移植', name='周期使用',
        desc='每隔一段时间使用一次手持物品（Tweakeroo: tweakPeriodicUse）。',
        params=(
            _p('intervalMs', '周期间隔(毫秒)', 'int', 1000, minimum=100, maximum=60000),
        ),
    ),
    FeatureDef(
        id='auto_tool_switch', group='Tweakeroo 移植', name='自动切换最佳工具',
        desc='挖掘方块前自动切换到背包里最合适的工具（Tweakeroo: tweakToolSwitch）。',
    ),
    FeatureDef(
        id='auto_weapon_switch', group='Tweakeroo 移植', name='自动切换最佳武器',
        desc='附近出现敌对生物时自动切换到背包里最好的武器（Tweakeroo: tweakWeaponSwitch）。',
        params=(
            _p('range', '索敌距离(格)', 'float', 6.0, minimum=1.0, maximum=16.0),
            _p('includePlayers', '把其他玩家也当目标', 'bool', False),
        ),
    ),
    FeatureDef(
        id='swap_broken_tools', group='Tweakeroo 移植', name='快坏工具自动替换',
        desc='手持工具/武器耐久低于阈值时自动换成背包里另一把。'
             '（Tweakeroo: tweakSwapAlmostBrokenTools）',
        params=(
            _p('threshold', '剩余耐久阈值', 'int', 10, minimum=0, maximum=1000),
        ),
    ),
    FeatureDef(
        id='hand_restock', group='Tweakeroo 移植', name='主手自动补货',
        desc='主手物品数量低于阈值时自动从背包里补一组。（Tweakeroo: tweakHandRestock）',
        params=(
            _p('threshold', '数量阈值', 'int', 16, minimum=0, maximum=64),
        ),
    ),
    FeatureDef(
        id='auto_switch_elytra', group='Tweakeroo 移植', name='鞘翅快坏自动换',
        desc='胸甲鞘翅耐久低于阈值时自动换上背包里的另一件鞘翅。'
             '（Tweakeroo: tweakAutoSwitchElytra）',
        params=(
            _p('threshold', '剩余耐久阈值', 'int', 10, minimum=0, maximum=500),
        ),
    ),
    FeatureDef(
        id='auto_switch_rockets', group='Tweakeroo 移植', name='空中自动放烟花',
        desc='穿鞘翅下落时自动使用烟花火箭加速；内置烟花节流。'
             '（Tweakeroo: tweakAutoSwitchRockets / TweakerMore: Firework Rocket Throttler）',
        params=(
            _p('minIntervalMs', '烟花最小间隔(毫秒)', 'int', 1500,
               minimum=100, maximum=10000),
        ),
    ),
    FeatureDef(
        id='permanent_sneak', group='Tweakeroo 移植', name='永久潜行',
        desc='保持潜行状态（Tweakeroo: tweakPermanentSneak）。',
    ),
    FeatureDef(
        id='permanent_sprint', group='Tweakeroo 移植', name='永久疾跑',
        desc='保持疾跑状态（Tweakeroo: tweakPermanentSprint）。',
    ),
    FeatureDef(
        id='pick_before_place', group='Tweakeroo 移植', name='放置前自动选方块',
        desc='放置方块前自动把快捷栏切到与视线目标相同的方块。'
             '（Tweakeroo: tweakPickBeforePlace）',
    ),
    FeatureDef(
        id='aim_lock', group='Tweakeroo 移植', name='瞄准锁定',
        desc='自动把视角对准最近的敌对生物（Tweakeroo: tweakAimLock）。',
        params=(
            _p('range', '锁定距离(格)', 'float', 6.0, minimum=1.0, maximum=32.0),
        ),
    ),
    # ------------------------------------------------------------------
    # TweakerMore 行为移植
    # ------------------------------------------------------------------
    FeatureDef(
        id='auto_respawn', group='TweakerMore 移植', name='自动重生',
        desc='死亡后自动点重生（TweakerMore: Auto Respawn）。',
    ),
    FeatureDef(
        id='safe_afk', group='TweakerMore 移植', name='安全挂机（防 AFK 踢出）',
        desc='挂机不动时周期性做很小动作（潜行/跳跃/转头），避免被服务器判 AFK 踢出。'
             '（TweakerMore: Safe AFK）',
        params=(
            _p('intervalSeconds', '动作间隔(秒)', 'int', 30, minimum=5, maximum=600),
        ),
    ),
    FeatureDef(
        id='auto_clean_container', group='TweakerMore 移植', name='自动清空容器',
        desc='打开箱子等容器时，自动把容器里的物品丢出去并按设置关闭界面。'
             '（TweakerMore: Auto Clean Container）',
        params=(
            _p('listType', '物品过滤方式', 'choice', 'all',
               choices=('all', 'whitelist', 'blacklist'),
               hint='all=全部丢；whitelist=只丢列表里的；blacklist=列表里的不丢'),
            _p('items', '物品列表（逗号分隔，如 diamond,iron_ingot）', 'str', ''),
            _p('closeAfter', '清空后自动关界面', 'bool', True),
        ),
    ),
    FeatureDef(
        id='auto_fill_container', group='TweakerMore 移植', name='自动填充容器',
        desc='打开容器时，自动把背包里数量最多的物品填进空槽位。'
             '（TweakerMore: Auto Fill Container）',
        params=(
            _p('threshold', '物品数量至少达到', 'int', 8, minimum=1, maximum=64),
        ),
    ),
    FeatureDef(
        id='auto_put_back_item', group='TweakerMore 移植', name='自动放回同类物品',
        desc='打开容器时，自动把背包里「容器里也有」的物品放回容器。'
             '（TweakerMore: Auto Put Back Matched Item）',
    ),
    FeatureDef(
        id='auto_pick_schematic_block', group='TweakerMore 移植', name='投影打印自动选取方块',
        desc='投影打印放置方块前自动从背包选出对应方块（TweakerMore: Auto Pick Schematic Block）。',
    ),
)

# 快速查找表
_BY_ID: Dict[str, FeatureDef] = {f.id: f for f in FEATURES}


def feature_by_id(fid: str) -> Optional[FeatureDef]:
    return _BY_ID.get(str(fid or '').strip())


def feature_ids() -> List[str]:
    return [f.id for f in FEATURES]


def defaults(fid: str) -> Dict[str, Any]:
    """某功能参数的默认值（含 enabled）。"""
    f = feature_by_id(fid)
    if f is None:
        return {'enabled': False}
    out: Dict[str, Any] = {'enabled': bool(f.default_enabled)}
    for p in f.params:
        out[p.key] = p.default
    return out


def groups() -> List[Tuple[str, List[FeatureDef]]]:
    """按界面分组顺序返回 [(分组名, [FeatureDef...])]。"""
    out: List[Tuple[str, List[FeatureDef]]] = []
    seen = set()
    for g in GROUP_ORDER:
        items = [f for f in FEATURES if f.group == g]
        if items:
            out.append((g, items))
            seen.add(g)
    for f in FEATURES:  # 兜底：没写进 GROUP_ORDER 的分组也列出来
        if f.group not in seen:
            out.append((f.group, [x for x in FEATURES if x.group == f.group]))
            seen.add(f.group)
    return out


def _coerce_param(p: FeatureParam, value: Any) -> Any:
    if p.kind == 'bool':
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            return value.strip().lower() in ('1', 'true', 'yes', 'on', 'y')
        return bool(p.default)
    if p.kind == 'int':
        try:
            v = int(float(str(value).strip()))
        except (TypeError, ValueError):
            v = int(p.default or 0)
        if p.minimum is not None:
            v = max(int(p.minimum), v)
        if p.maximum is not None:
            v = min(int(p.maximum), v)
        return v
    if p.kind == 'float':
        try:
            v = float(str(value).strip())
        except (TypeError, ValueError):
            v = float(p.default or 0)
        if p.minimum is not None:
            v = max(float(p.minimum), v)
        if p.maximum is not None:
            v = min(float(p.maximum), v)
        return v
    if p.kind == 'choice':
        v = str(value if value is not None else '').strip()
        return v if v in p.choices else str(p.default)
    # str / file
    if value is None:
        return str(p.default or '')
    return str(value)


@dataclass
class FeaturesConfig:
    """config.json 的 ``features`` 段：``{feature_id: {enabled, ...params}}``。"""

    values: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    # ---------------- 读取 ----------------
    def get(self, fid: str) -> Dict[str, Any]:
        """取某功能的完整配置（默认值 + 已保存值）。"""
        out = defaults(fid)
        raw = self.values.get(fid) if isinstance(self.values, dict) else None
        if isinstance(raw, dict):
            f = feature_by_id(fid)
            if f is None:
                return out
            for p in f.params:
                if p.key in raw:
                    out[p.key] = raw[p.key]
            out['enabled'] = bool(raw.get('enabled'))
        return out

    def enabled(self, fid: str) -> bool:
        raw = self.values.get(fid) if isinstance(self.values, dict) else None
        if isinstance(raw, dict):
            return bool(raw.get('enabled'))
        f = feature_by_id(fid)
        return bool(f.default_enabled) if f is not None else False

    def param(self, fid: str, key: str, default: Any = None) -> Any:
        f = feature_by_id(fid)
        if f is None:
            return default
        p = next((x for x in f.params if x.key == key), None)
        if p is None:
            return default
        return self.get(fid).get(key, default)

    # ---------------- 写入 ----------------
    def ensure(self, fid: str) -> Dict[str, Any]:
        if not isinstance(self.values, dict):
            self.values = {}
        cur = self.get(fid)
        self.values[fid] = cur
        return cur

    def set_enabled(self, fid: str, enabled: bool) -> None:
        if feature_by_id(fid) is None:
            return
        cur = self.ensure(fid)
        cur['enabled'] = bool(enabled)

    def set_value(self, fid: str, key: str, value: Any) -> None:
        f = feature_by_id(fid)
        if f is None:
            return
        p = next((x for x in f.params if x.key == key), None)
        if p is None:
            return
        cur = self.ensure(fid)
        cur[key] = _coerce_param(p, value)

    def update(self, fid: str, data: Dict[str, Any]) -> None:
        f = feature_by_id(fid)
        if f is None or not isinstance(data, dict):
            return
        cur = self.ensure(fid)
        if 'enabled' in data:
            cur['enabled'] = bool(data.get('enabled'))
        for p in f.params:
            if p.key in data:
                cur[p.key] = _coerce_param(p, data[p.key])

    # ---------------- 校验 / 导出 ----------------
    def validate(self) -> None:
        """清洗已保存的项：丢弃未知功能 / 非字典项，并按参数定义强制类型。

        注意：不把未保存的功能补进 ``values``（保持 config.json 精简，
        未出现的功能用 ``get()`` 取默认值即可）。
        """
        clean: Dict[str, Dict[str, Any]] = {}
        raw_all = self.values if isinstance(self.values, dict) else {}
        for fid, raw in raw_all.items():
            f = feature_by_id(str(fid))
            if f is None or not isinstance(raw, dict):
                continue
            cur: Dict[str, Any] = {'enabled': bool(raw.get('enabled'))}
            for p in f.params:
                cur[p.key] = _coerce_param(p, raw.get(p.key, p.default))
            clean[f.id] = cur
        self.values = clean

    def to_engine(self) -> Dict[str, Dict[str, Any]]:
        """给 Node 引擎的配置快照（补全默认值，但不改动已保存的 values）。"""
        out: Dict[str, Dict[str, Any]] = {}
        raw_all = self.values if isinstance(self.values, dict) else {}
        for f in FEATURES:
            raw = raw_all.get(f.id)
            raw = raw if isinstance(raw, dict) else {}
            cur: Dict[str, Any] = {
                'enabled': bool(raw.get('enabled', f.default_enabled))}
            for p in f.params:
                cur[p.key] = _coerce_param(p, raw.get(p.key, p.default))
            out[f.id] = cur
        return out

    def to_dict(self) -> Dict[str, Any]:
        return {'values': {fid: dict(vals) for fid, vals in (self.values or {}).items()}}

    @classmethod
    def from_dict(cls, data: Any) -> 'FeaturesConfig':
        cfg = cls()
        if isinstance(data, dict):
            vals = data.get('values')
            if isinstance(vals, dict):
                cfg.values = {str(k): dict(v) for k, v in vals.items()
                              if isinstance(v, dict)}
        cfg.validate()
        return cfg
