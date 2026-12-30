# -*- coding: utf-8 -*-
"""
海底世界任务（周常）。

薄子类：全部逻辑在 WeeklyBaseTask（mhxy/tasks/weekly_base.py）：
多人任务先自动组队、组好后只驱动队长窗口，循环跑「领任务 → 做任务 → 判完成 → 再开新一轮」。
本类只写名称/标题/标定差异——活动卡片、进入战斗等模板在页面标定向导里各自框选。

海底世界专属（user 2026-12-30）：点完活动卡片「参加」后自动寻路到 NPC，直接弹出「选择玩法」
界面，没有单独的 NPC「参加活动」按钮步骤。故本类：
  · NEEDS_CONFIRM = False —— 不走基类的 confirm（「参加活动」按钮）点击步骤，向导里也不列该项；
  · NEEDS_SELECT_PLAY = True —— 点完「选择玩法」界面里要点的玩法（必标 `select_play`），
    再点公共「确认」按钮才真正进任务场景；「确认」复用全局共享 gg_next（「任务配置」页
    「全局共享标定」卡里标的「确定按钮」，与抓鬼同款）。
"""

from .weekly_base import WeeklyBaseTask, without_templates, with_templates
from .base import register  # noqa: F401


@register
class UnderwaterTask(WeeklyBaseTask):
    name = "underwater"
    title = "海底世界"
    description = "周常：海底世界（多人组队，队长跑循环；点参加后选玩法+确认，漫无目标时自动中止）"
    # 本活动点完「参加」自动寻路后直接弹「选择玩法」界面：既没有「领取任务」，
    # 也没有单独的 NPC「参加活动」按钮 → 向导里两项都不列；
    # 保留海底世界专属的「选择玩法」（必标），点完它再点公共确认按钮才进场景。
    CALIBRATION = with_templates(
        without_templates(WeeklyBaseTask.CALIBRATION, "claim_task", "confirm"),
        ("select_play", "选择玩法",
         "点完活动卡片「参加」自动寻路后弹出的「选择玩法」界面里，要点选的那个玩法按钮/图标"
         "（框按钮本身）。脚本点了它之后会再点公共标定的「确定按钮」确认，才真正进任务场景。必标。"),
    )
    NEEDS_CONFIRM = False
    NEEDS_SELECT_PLAY = True
