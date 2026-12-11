"""汛痕复原：面向观测分钟的历史 as-of 查询。

与日常水情检索不同，复原只认在选定分钟观测、已公开且至今仍有效（未被撤回）的
原报。换表只更换现役设备，不改变当年底稿，因此复原不按当前设备代次过滤。
"""

from .freshness import code, integer

PURPOSE = "汛痕复原"
PENDING_MARK = "浪尖待核"


def is_verified(alert):
    """底片是否已核清。显式 verified 优先；否则以标题批注兜底。"""
    if "verified" in alert:
        return alert["verified"] is True
    return PENDING_MARK not in str(alert.get("title", ""))


def restoration_query(query):
    if not isinstance(query, dict) or query.get("purpose") != PURPOSE:
        return None
    code(query.get("reach"), "河段")
    integer(query.get("minute"), "观测分钟")
    return query


def restore(query, records):
    reach = code(query.get("reach"), "河段")
    minute = integer(query.get("minute"), "观测分钟")
    eligible = [
        alert for alert in records
        if alert.get("kind") == "alert" and alert.get("public") is True
        and alert.get("reach") == reach and alert.get("topic") == "stage"
        and alert.get("observed") == minute
    ]
    # 每个测站只计一次，避免同一站多张原报把有据站数重复计入。
    stations = {alert["station"] for alert in eligible}
    reported_peak = max((alert["value_mm"] for alert in eligible), default=None)
    verified = [alert for alert in eligible if is_verified(alert)]
    line_height = max((alert["value_mm"] for alert in verified), default=None)
    doubtful = [
        alert for alert in eligible
        if not is_verified(alert) and (reported_peak is None or alert["value_mm"] >= reported_peak)
    ]
    if line_height is None:
        reason = "无已核清原报可作展线依据，暂不落笔。"
    elif doubtful and reported_peak is not None and reported_peak > line_height:
        reason = (f"原报峰值 {reported_peak} 毫米仅由未核清（带「{PENDING_MARK}」批注）的孤证支持，"
                 f"可能是船浪而非洪峰；展线采用 {len({a['station'] for a in verified})} 站核清底稿"
                 f"共同支持的 {line_height} 毫米，存疑峰值在图上注明，不刻进展墙。")
    else:
        reason = (f"展线高度 {line_height} 毫米由核清底稿支持，无更高的存疑孤证，"
                 f"可据此刻线。")
    return {
        "purpose": PURPOSE,
        "reach": reach,
        "minute": minute,
        "reported_peak_mm": reported_peak,
        "evidenced_stations": len(stations),
        "line_height_mm": line_height,
        "line_reason": reason,
        "doubtful_peak_mm": doubtful[0]["value_mm"] if doubtful and reported_peak > (line_height or -1) else None,
        "items": [
            {"id": alert["id"], "station": alert["station"], "value_mm": alert["value_mm"],
             "verified": is_verified(alert)}
            for alert in sorted(eligible, key=lambda alert: (-alert["value_mm"], alert["id"]))
        ],
    }
