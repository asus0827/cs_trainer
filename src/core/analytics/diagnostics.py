"""组件 7B：规则化中文错因诊断建议生成器。"""

from __future__ import annotations
from typing import Any, Dict, List


def generate_diagnostics(drill_type: str, summary_data: Dict[str, Any]) -> List[str]:
    """根据单局汇总指标生成 2~4 条清晰、可立刻执行的中文改进建议。"""
    tips: List[str] = []
    d: Dict[str, Any] = summary_data.get("details", {})

    # 1. 急停类诊断
    cs_total = d.get("cs_total", 0)
    if cs_total > 0:
        ov = d.get("cs_overlap_pct", 0.0)
        gap = d.get("cs_gap_pct", 0.0)
        over_s = d.get("cs_overstrafe_pct", 0.0)
        perf = d.get("cs_perfect_pct", 0.0)

        if ov >= 25.0:
            tips.append(
                f"本组 {ov:.0f}% 的急停出现按键重叠（Overlap），建议降低速度刻意练习“先抬原键、再点反键”，消除 AD/WS 同按抵消。"
            )
        if gap >= 25.0:
            tips.append(
                f"本组 {gap:.0f}% 存在切键空窗过长（>30ms），松开原方向键后反键衔接偏慢，建议缩短两指交替间隔。"
            )
        if over_s >= 22.0:
            tips.append(
                f"本组 {over_s:.0f}% 出现反按过久导致反向滑出，反方向键只需短促轻点约 70~100ms 将速度归零即可立刻抬起。"
            )
        if perf >= 70.0:
            tips.append(f"急停节奏非常扎实（完美率 {perf:.0f}%，平均进窗 {d.get('cs_avg_stop_ms', 0):.0f}ms），可尝试关闭视觉辅助进行盲练考核。")

    # 2. 急停-开火协调同步诊断
    if drill_type in ("strafe_shoot", "cs_continuous", "cs_repeat") and summary_data.get("shots_fired", 0) >= 3:
        acc_shot = d.get("accurate_shot_pct", 100.0)
        sync_ms = d.get("avg_sync_delta_ms", 0.0)
        if acc_shot < 75.0 or sync_ms < -10.0:
            tips.append(
                f"移动中提前开火偏多（精准窗口开火率 {acc_shot:.0f}%，同步差 {sync_ms:+.0f}ms），存在明显滑步枪，请稍延后约 25~40ms 点击左键。"
            )
        elif sync_ms > 90.0:
            tips.append(
                f"急停停稳后出枪偏犹豫（同步差 +{sync_ms:.0f}ms），建议在速度跌破绿色精准线的瞬间果断同步开火。"
            )

    # 3. 瞄准干净利落度与反应诊断
    if drill_type not in ("cs_repeat", "cs_continuous") and summary_data.get("shots_fired", 0) >= 3:
        ov_rate = d.get("overshoot_rate_pct", 0.0)
        ov_deg = d.get("avg_overshoot_deg", 0.0)
        path_eff = d.get("path_efficiency_pct", 100.0)
        micro_ms = d.get("avg_micro_time_ms", 0.0)
        irt = d.get("avg_irt_ms", 0.0)
        confirm = d.get("avg_confirm_ms", 0.0)

        if ov_rate >= 32.0:
            tips.append(
                f"有 {ov_rate:.0f}% 的拉枪存在甩过头回拉（平均过冲 {ov_deg:.2f}°），建议加练【干净利落度专项】或尝试微降灵敏度 5%~8%。"
            )
        if 0.0 < path_eff < 80.0:
            tips.append(
                f"拉枪轨迹弯曲度偏高（路径效率 {path_eff:.0f}%），建议放慢初期出枪节奏，刻意拉直两点间的直线路径。"
            )
        if micro_ms > 190.0 or confirm > 160.0:
            tips.append(
                f"到达目标后的确认微调偏慢（确认耗时 {confirm:.0f}ms），建议信任第一段大甩落点，减少在靶边小碎步徘徊。"
            )
        elif irt > 270.0:
            tips.append(
                f"视觉启动反应略偏慢（IRT {irt:.0f}ms），建议保持眼神聚焦准星周围余光扫描，减少眼球过度追靶。"
            )

    # 4. 专项项目定制建议
    if drill_type == "headshot_line":
        keep = d.get("head_line_keep_pct", 0.0)
        err = d.get("head_line_avg_err_deg", 0.0)
        if keep < 75.0:
            tips.append(f"爆头线保持率为 {keep:.0f}%（垂直均差 {err:.2f}°），移动拉枪时注意锁定手腕俯仰，减少上下漂移。")
    elif drill_type in ("spray_control", "burst_8"):
        segs = d.get("spray_segments", {})
        if segs.get("1-8", 100.0) < 65.0:
            tips.append(f"前 8 发垂直下压命中率仅 {segs.get('1-8', 0):.0f}%，建议先开启引导点（Ghost Dot）固化前 8 发垂直下拉速度。")
        elif drill_type == "spray_control" and segs.get("9-18", 100.0) < 45.0:
            tips.append(f"第 9~18 发横拉转折段精度下降明显（{segs.get('9-18', 0):.0f}%），重点记牢第 8 发后的横向转向时机。")
    elif drill_type == "awp_hold":
        bait_total = d.get("bait_total", 0)
        bait_pct = d.get("bait_resist_pct", 100.0)
        if bait_total > 0 and bait_pct < 75.0:
            tips.append(f"防骗枪成功率 {bait_pct:.0f}%，多次被敌方肩探假晃骗出空枪，建议确认人物越过准星提前量再击发。")
    elif drill_type == "endurance":
        ret = d.get("endurance_retention_pct", 100.0)
        if d.get("fatigue_triggered") or ret < 85.0:
            tips.append(f"后半程稳定度留存率 {ret:.0f}%，已出现明显肌肉疲劳衰减，建议立刻拉伸手腕前臂 1 分钟再继续训练。")
    elif drill_type == "tracking":
        tot = d.get("time_on_target_pct", 0.0)
        if tot < 55.0:
            tips.append(f"准星在靶时间占比 {tot:.0f}%，面对高速 AD 晃身切忌过度预判，坚持“看到变向再平滑追随”的反应跟枪。")
    elif drill_type == "micro_adjust":
        first_hit = d.get("micro_first_hit_pct", 100.0)
        ov_rate = d.get("overshoot_rate_pct", 0.0)
        avg_dist = d.get("avg_micro_dist_deg", 0.0)
        if ov_rate >= 28.0:
            tips.append(
                f"在平均 {avg_dist:.1f}° 的小幅微调中仍有 {ov_rate:.0f}% 过冲，说明手腕/指尖发力偏猛或灵敏度偏高，建议放轻握鼠力度。"
            )
        if first_hit < 72.0:
            tips.append(
                f"首发微调命中率 {first_hit:.0f}%，建议微调末端增加 20ms 视觉确认再扣扳机，优先保证一发爆头稳度再提速。"
            )
    elif drill_type == "mouse_control":
        tot = d.get("time_on_target_pct", 0.0)
        core = d.get("mc_core_lock_pct", 0.0)
        smooth = d.get("mc_smoothness_score", 0.0)
        jitter = d.get("mc_jitter_deg_s", 0.0)
        if jitter >= 6.0:
            tips.append(
                f"检测到手部微颤/顿挫偏明显（抖动指数 {jitter:.1f}），建议放松虎口与无名指捏力，用手臂前臂带动平滑移动。"
            )
        if smooth < 68.0:
            tips.append(
                f"速度匹配平滑度为 {smooth:.0f} 分，跟球时容易忽快忽慢，建议专注感受靶球速度而非逐点猛追。"
            )
        if tot >= 75.0 and core < 45.0:
            tips.append(
                f"整体在靶率已达 {tot:.0f}%，但核心锁心率仅 {core:.0f}%，可在贴近靶心时加入轻柔手腕微修正提高中心锁定。"
            )
        elif tot < 60.0:
            tips.append(
                f"在靶率 {tot:.0f}%，建议先按 G 切换到【水平匀速】模式建立均匀跟速手感，再过渡到 8 字曲线与复合弧线。"
            )

    if not tips:
        overall = summary_data.get("overall_score", 0.0)
        if overall >= 85.0:
            tips.append("本组各项核心指标均衡出色！可以适当调小目标尺寸或切换盲练模式进一步拔高上限。")
        else:
            tips.append("整体发挥稳定，建议坚持每天 10~15 分钟短组高频练习，重点追踪单局复盘中的最差 3 枪轨迹。")

    return tips[:4]
