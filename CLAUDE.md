# CLAUDE.md —— 项目交接说明

用中文交流，代码/命令/文件名保持英文。

> **维护原则：小而精。** 本文件每次会话都会被加载，只写长期有效的东西：是什么、用户拍板的约束、
> 架构地图、怎么跑、踩过且会复发的坑。不写 changelog、当前状态、验证记录、任务清单（查 `git log`）。
> 实现细节看代码 docstring，这里只留一句话和指针；每次更新先问「三个月后还成立吗」。

## 这是什么

《梦幻西游：时空》Windows 客户端辅助脚本，带 GUI。原理：**截屏 + OpenCV 图像识别 + 拟人化模拟输入**，
不读内存、不注入进程。功能清单以 GUI 和 `tasks.base.all_tasks()` 为准，不在这里重复列。
⚠️ 违反游戏用户协议、有封号风险，已多次告知用户；用户知情并要求用小号测。仅供学习交流。

## 用户拍板的硬约束

1. **抢关注**：模板命中即抢，不读价格、不上 OCR 过滤；模板只框装备本身。
   **例外「抢非珍品」**：必须用 `core/ocr.py`（RapidOCR）按限价过滤，不做数字模板。
   游戏**没有固定刷新按钮**：每轮刷新 = 重走「点左侧类别 → 点右侧商品 → 进货架」；货架内画面静止不上新，必须退出重进。
2. **拟人化**：贝塞尔曲线移动、加减速、落点随机偏移、按下/抬起与间隔抖动、偶尔走神。
   识别命中后立即点击，不再做点击前停顿（user 拍板，原 0.5~1.5s 停顿逻辑已全局移除）；
   识别命中点击统一走 `base.Task.click_after_hit(...)`，移速常量写死在 `core/input.py`，不进 config，不上设置页。
   例外：sniper、弹窗守卫点关闭×、抓鬼双击第二下、非识别驱动的盲点（区域中心、`ui_state` 交替右键）。
3. **底层输入**：鼠标走 Windows `SendInput`（`core/input.py`），越底层越好；已如实告知只有硬件/驱动级才可能真不可检测。
4. **安全**：preflight 自检 + 多重急停（停止按钮、急停热键默认 Ctrl+Alt+F12、鼠标甩角默认右上角）。
   甩角由 GUI 轮询真实光标实现（`SendInput` 不走 pyautogui FAILSAFE）；停止走 `app.stop_all_tasks()`，
   停在原子动作之间，单次拟人移动/点击会走完。任务无演练/实战模式，启动即实跑，未就绪拒跑。
5. **用户基本不读代码**：只在明确告知「需要你手动改/操作」时才让用户动手；能一键/GUI 就傻瓜化。
6. **模块化、可持续扩展**，GUI 现代简约、信息密度适中。
7. **活动列表卡片**：入口是卡片、默认两张一排，右侧有「参加」。找「参加」只能在条目所属卡片的列内找，
   不能横向扫到列表右缘（曾点进隔壁卡）。**优先用公共模板 `join_button` 在条目所属列内匹配**（可选标定），
   命中须落在本行带容差内防误点隔壁行；模板未标定或未命中时用 **OCR 兜底**（固定几何窄横条直接送 rec 识别
   「参加」二字，不经 Otsu/切行，`_join_ocr_geom` / `_find_join_ocr`）。公共标定 `activity_card` 只用于
   行带、列宽/列数和贴边判定；`join_done` 模板仍用于判「完成」。列表滚动**每次固定 1 格**，方向沿用
   `scroll_step` 正负。排数可用 `tasks.<name>.loop.activity_columns` 调整。
   实现见 `core/ocr.py`（`find_line_text` / `read_line_texts`）、`core/config.py`、`tasks/base.py`
   （`_find_join_on_row` / `_find_join_in_column` / `_find_join_ocr` / `_activity_scroll_step`）。
8. **GUI 文字换行**：所有可能超一行的说明文字一律 `theme.bind_wraplength(label)` + `sticky="ew"`/`fill="x"`，
   **禁止写死 `wraplength=数字`**；改动前先看 `theme.bind_wraplength` 的 docstring（误解会截断/振荡）。
9. **多开通用**：
   - 所有窗口须同尺寸（共用标定点）；一只鼠标，操作某号前先 `activate()` 切前台，绝不在后台号瞎点。
   - 抓图统一 `GameWindow.grab_screen`（遮挡感知：前台直抓；后台抽查中心+四角，未被遮直接抓，真被遮才
     `activate()`，失败返回 `None` 宁缺勿错；`grab_auto_activate=false` 可关）。
   - 排布为「基准尺寸 + 2列×2行」，最多 5 窗、第 5 窗居中（`window.work_area()`）。
10. **GUI tick 去抖**：被 `App._tick` 反复调用的 `pump()`/镜像控件只能状态真变了才 `configure`；
    customtkinter 按钮带颜色参数 configure 会无条件重绘，无脑每 tick 调会让可见页频繁闪烁。
11. **匹配缓存**：只能复用「最近一帧对象」并强引用该帧与模板（identity 判等），**绝不按 `id()` 跨帧缓存**——
    地址复用会把旧帧命中套到新帧上，导致无限连点。标定/重载模板时清缓存。同位置连点看门狗仍在
    `dungeon_base._run_rounds`。
12. **共享标定**：活动列表 `activity_list`、背包列表 `bag_list` 和公共模板（`battle_flag`、
    `clock`、`join_button`、`gg_next`、`back_close`、`popup_close`、`activity_ui_flag`、红蓝药相关等）都存 `tasks.shared`，
    只在「通用」页公共标定标一次；`task_config()` 运行时叠加进各任务，标定写共享键时只写 `tasks.shared`。
    键集合/必标关系在 `core/config.py` 的 `SHARED_*` / `TASK_SHARED_*`。`back_close` 等多样式模板走
    `MULTI_TPL_KEYS` + `tpl_paths()`。拓印资产不在此，存 `tasks.tuoying`（工具页）。
13. **日志**：统一走「全局日志面板」（`App.log_line`），新页面不要自建日志框；页面设 `LOG_SOURCE` 转发，
    任务日志带 `current_log_source` 动态来源。除面板外逐行落盘 `logs/日志-YYYYMMDD_HHMMSS.log`。
14. **日常链**：`tasks.daily.steps` 的规整/顺序唯一基准是 `tasks.daily.normalize_flow_steps`
    （弹窗、起始页摘要、引擎 `_enabled_steps` 同源，严格按存储顺序跑，普通任务/组队/解散/整理背包均可重复出现，
    定时/关机整条链各至多一个；定时按存储位置在各号走到该步时汇合等到设定时刻再继续，关机固定链尾）。
    新任务行自动补末尾、默认启用（显式禁用的保留）；单跑时 `explicit_steps=True` 不补行。
    旧配置首次加载由 `core/config.py::_migrate_daily_timing_inline` 把已有 timing 行挪到链首一次性迁移。
    **单跑**只按该任务流程走：不套整链时间/定时，绝不跑完关机，不按「跑完解散」收尾，不触发整理背包步骤/自动整理。
    **勾选为空 = 刷副本整步不跑**；勾选顺序不决定执行顺序，副本顺序唯一来源 `base.dungeon_display_names()`。
    区分：日常流程里的「整理背包」步骤不检测满、走到即直接整理；旧版任务交接点的「自动整理背包」
    （`auto_organize`）检测到背包满图标（`bag_full_icon`）才整理，单个任务执行中不触发。
    工具页「整理背包」仿抢关注页内勾选窗口（仅本次运行内存注入 `tasks.organize_bag.targets`、不落盘、
    独立于全局 targets），只影响工具一键运行，不影响日常链整理背包/旧版自动整理背包。
15. **协作**：仅当用户明确说「提交并推送」才 commit/push；不要 `git add -A`，只挑本次相关文件；
    `.opencode/` 不入库。

## 架构地图（包名 mhxy/）

```
start.py / 启动.bat   装依赖 + 启动 GUI
config.json           用户配置（tasks.<任务> 命名空间）；config.example.json 示例
templates/  captures/  logs/  recordings/  模板图、留证截图、运行日志、录屏
mhxy/core/            通用基础设施（与玩法无关）
  config.py           默认配置/读写/task_config 叠加/迁移/共享键集合
  window.py           GameWindow：窗口定位、坐标换算、activate、遮挡感知 grab_screen
  vision.py           模板加载/保存/match/match_multi/frame_diff/诊断留证/单帧匹配缓存
  ocr.py              RapidOCR（抢非珍品读价）
  input.py            Mouse：SendInput 底层、拟人移动/点击/滚轮/滑动
  scan.py             scroll_search：通用滚动查找
  context.py/runner.py  TaskContext、TaskRunner 后台线程与日志队列
  rotation.py         多开非阻塞轮转推进器
  teaming.py          TeamFormation：组队握手 + run_disband
  inventory.py        InventoryOrganizer：整理背包共享编排
  tuoying_flow.py     拓印临摹弹窗共享流程（副本/宝图共用）
  account_history.py  登录账号库；leader_history.py 队长 ID 库；scribble.py 描摹算法
  updater.py          源码环境检查更新（fetch + clean + ff-only）
  recorder.py/retention.py 录屏与日志清理
mhxy/tasks/           可插拔任务（@register；base.Task + __init__.py 导入注册）
  base.py             任务基类、注册表、活动卡片/参加定位、轮转包装、急停/弹窗守卫挂点
  daily.py / daily_flow.py  日常链引擎（个人链/多人屏障/单跑构建）
  dungeon_base.py     副本通用基类：标定/进本/统一轮询/拓印/看门狗
  dt_*.py, maze_tower.py, sect_gate.py, underwater.py  薄子类副本与周常
  weekly_base.py      周常共用骨架；login.py 登录游戏
  sniper.py, snipe_nonpremium.py  抢关注
  escort.py, treasure_map.py, secret_realm.py, appreciation.py, guaguale.py,
  guild_checkin.py, activity_reward.py, sanjie.py  各玩法任务
  dungeon.py, disband.py, organize_bag.py, tuoying.py  组队/解散/整理背包/拓印独立入口
mhxy/ui/              界面与组件（theme/app/各弹窗/标定对话框/页面 pages/）
  ui_state.py         主界面判定、标志判定、回主界面、找弹窗/面板关闭按钮
```

## 开发约定

- 任务在后台线程跑，只通过 `ctx.log(msg, level)` 输出（info/hit/warn/error），循环勤查
  `ctx.should_stop()`，绝不直接碰 GUI。配置存 `tasks.<name>.*`。
- 多开轮转用 `core/rotation.py` 状态机并接入 `base.Task._make_rotation()`：
  **监控态未触发转移时绝不 `_goto`**，否则在一个号上空转会饿死别号。
- 加新任务：新建 `mhxy/tasks/xxx.py` 写 `@register class XxxTask(Task)`，在 `tasks/__init__.py` import，
  在 `ui/app.py` 仿现有页面接导航。加新副本：`is_dungeon = True` 并在 `tasks/__init__.py` import，
  `base.dungeon_tasks()` 自动纳入；副本共用 `tasks.dungeon` 标定，顺序与进本序号统一走 `base.dungeon_display_names()`。
- 标定由 `ui/calibrate_dialog.py` 按 `CALIBRATION` spec 驱动；preflight 校验必标模板/区域，
  就绪判定与引擎读同一份 `task_config()` 合并结果。
- 队长 ID 库（`ui/leader_gallery.py`）：激活图路径永远 `templates/tm_leader_id.png`，切换 = 字节覆盖该文件，
  不改 config 路径串；入口在选择窗口对话框和配置页。
- 组队设置统一存 `tasks.teaming`（`captain_index`、`skip_team`、`auto_disband`），入口在「日常」页设置区、
  「选择窗口」对话框（单开隐藏队长区）和周常设置卡；「任务配置」页不放组队开关。日常整趟多个多人步只组一次队，
  队伍保留到最后再按「跑完解散」处理。任务单跑时按自身需要正常组队，但不套整链收尾。
- 日常分区：`CHAINABLE_SINGLE`（每窗独立链）/`MULTI_BARRIER`（集体屏障）；`CHAINS_PER_WINDOW=True` 的任务
  用 `make_chain_driver` 轮转。三界奇缘/趣味鉴赏/刮刮乐设 `CHAIN_SEQUENTIAL=True` 逐号顺序跑。
  专区/顺序/补行必须同源（`tasks.daily.GROUPS`、`normalize_flow_steps`、`daily_card.enabled_chain_entries`、`_enabled_steps`）。
- 宝图、副本、秘境、运镖、抓鬼等玩法细节和状态机只看各文件头部 docstring + `git log`，不在此复述。
  当前通用参数（阈值、超时、滚动步数等）以 `config.py` 为准。
- 侠士进本：点完「进入」后队长窗等「准备弹窗/拓印弹窗」二选一；**队长窗口没有「准备」按钮，绝不当等待对象**，
  弹窗标志 `ready_popup` 只作信号；队员用 `ready` 轮询点准备，超时回队长重点「进入」。
- 拓印：只沿图案骨架描、只描图案本身（不盖满整区，完成度按 >60% 判）；上传后可能再弹同图案，
  轮询「未完成态/拓印标题」决定续描或完成；队长重进封顶 `tuoying_reenter_max`；拓印期间暂停弹窗守卫。
- 刮刮乐：一笔连贯斜蛇形、只刮一遍，到边直接反向，禁止「x 不变只变 y」的竖直段；边缘可随机探出约框宽 1/10；
  实现 `Mouse.scratch_to` + `GuagualeTask._serpentine_points`。
- 登录游戏：自己起客户端，不在 daily 链；入口只有「日常」页登录区（账号库：每账号只标一张账号卡、账号下可加多个角色卡；有序队列最多 5 条「账号+角色」目标）。
- 红蓝药补充有全任务显式检查 `base._poll_hpmp_all_windows`：任务开始/结束强制、等待期按
  `hpmp_guard.interval_sec` 跨任务全局节流、日常链每窗口子任务/整理背包边界、抓鬼脱战后；先只读
  认专属标识 `hpmp_popup`/`hpmp_shop_flag`（至少一个）与药水/购买模板，命中才切前台复用
  `_handle_hpmp_purchase` 并恢复原前台；绝不能只凭通用 `gg_next`/`buy_button` 触发。
  被动弹窗守卫仍在 `Task._interruptible_sleep`；`POPUP_GUARD_OFF`（登录/抢关注）与
  `_trace_active`（拓印临摹）期间两者都挂起。
  拓印自动开关 `tasks.tuoying.enabled` 默认开；上传后轮询「未完成态/拓印标题」决定续描或完成，
  资产未标定转手动兜底，不阻塞就绪。
- 检查更新仅源码 git 环境可用：fetch 后只在工作区干净且可快进时 `merge --ff-only`；脏工作区/分歧/无 git
  一律中止且绝不覆盖；成功后提示手动重启，不自动拉起进程。

## 怎么跑与验证

- 用户侧：双击 `启动.bat` → 界面标定/加装备 → 在 captures/ 或日志确认 → 就绪后点运行。
- 停止：界面停止按钮、急停热键、鼠标甩角；三种都停所有页面 runner。
- 改动后最低验证：`python -m compileall -q mhxy`，涉及配置时校验 `config.example.json` 合法，逻辑改动做纯逻辑模拟。
  识别/点击/多开轮转手感需用户开 2~3 个号实测；报 bug 先按「哪个任务哪一步点歪/没识别」定位。
- 调试/预览产物只写仓库内 `captures_debug/` 或临时目录 `C:\Users\hq\AppData\Local\Temp\opencode`，
  不碰桌面（不要传 `--out` 指到桌面）。
- 环境：Windows 11，PowerShell；git push 走 Clash 代理端口 7897；PowerShell 5 不支持 `&&`，用 `;`。
