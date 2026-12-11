from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import perf_counter

from app.domain.restoration import PURPOSE, restore
from app.errors import BusinessError
from app.inventory import rows_at_head
from tests.support import CatalogCase, PUBLISHER, VIEWER

REACH = "olddock"
MINUTE = 410
STATIONS = [f"S{i}" for i in range(1, 9)]
PEAK_ID = "RA-PEAK"


def station_records(peak_verified=False):
    storm = {"id": "D41", "kind": "storm", "reach": REACH, "start": 290, "end": 447}
    sensors = [
        {"id": station, "kind": "sensor", "reach": REACH, "epoch": 1,
         "installed": 290, "serial": f"SN-{station}-1"}
        for station in STATIONS
    ]
    alerts = [
        {"id": f"RA-{station}", "kind": "alert", "title": f"{station} 水位", "station": station,
         "epoch": 1, "topic": "stage", "reach": REACH, "storm": "D41", "observed": MINUTE,
         "confidence": 90, "public": True, "value_mm": 3100, "verified": True}
        for station in STATIONS[:7]
    ]
    alerts.append({
        "id": PEAK_ID, "kind": "alert", "title": "浪尖待核 峰值水位", "station": STATIONS[7],
        "epoch": 1, "topic": "stage", "reach": REACH, "storm": "D41", "observed": MINUTE,
        "confidence": 90, "public": True, "value_mm": 3140, "verified": peak_verified})
    return [storm, *sensors, *alerts]


def restoration_query():
    return {"purpose": PURPOSE, "reach": REACH, "minute": MINUTE}


class RestorationDomainTests(CatalogCase):
    def test_domain_reports_peak_evidence_and_conservative_line(self):
        result = restore(restoration_query(), station_records())
        self.assertEqual(result["reported_peak_mm"], 3140)
        self.assertEqual(result["evidenced_stations"], 8)
        self.assertEqual(result["line_height_mm"], 3100)
        self.assertEqual(result["doubtful_peak_mm"], 3140)
        self.assertIn("浪尖待核", result["line_reason"])
        self.assertEqual(len(result["items"]), 8)

    def test_verified_peak_lets_the_line_hold_the_flood_crest(self):
        result = restore(restoration_query(), station_records(peak_verified=True))
        self.assertEqual(result["reported_peak_mm"], 3140)
        self.assertEqual(result["line_height_mm"], 3140)
        self.assertIsNone(result["doubtful_peak_mm"])

    def test_title_annotation_alone_marks_a_pending_alert(self):
        records = station_records()
        for alert in records:
            if alert.get("id") == PEAK_ID:
                alert.pop("verified")
        result = restore(restoration_query(), records)
        self.assertEqual(result["line_height_mm"], 3100)
        self.assertEqual(result["doubtful_peak_mm"], 3140)

    def test_private_and_other_minute_alerts_are_not_evidence(self):
        records = station_records()
        next(alert for alert in records if alert["id"] == "RA-S1")["public"] = False
        next(alert for alert in records if alert["id"] == "RA-S2")["observed"] = MINUTE - 1
        result = restore(restoration_query(), records)
        self.assertEqual(result["evidenced_stations"], 6)
        self.assertEqual(result["reported_peak_mm"], 3140)

    def test_empty_evidence_uses_null_height_not_a_zero_line(self):
        result = restore(restoration_query(), [])
        self.assertIsNone(result["reported_peak_mm"])
        self.assertIsNone(result["line_height_mm"])
        self.assertEqual(result["evidenced_stations"], 0)

    def test_malformed_restoration_query_rejected(self):
        with self.assertRaises(ValueError):
            restore({"purpose": PURPOSE, "reach": REACH, "minute": False}, station_records())


class RestorationServiceTests(CatalogCase):
    def publish_records(self, records, key):
        self.edit("ingest", {"events": [
            {"id": row["id"], "sequence": 1, "record": row} for row in records
        ]}, key)
        return self.edit("publish", {"revision": 1, "expected_generation": self.seed()}, f"{key}-pub")

    def test_full_scenario_peak_withdrawal_and_resurrection_guard(self):
        before = self.publish_records(station_records(), "seed-scene")["generation"]
        first = self.catalog.restore(VIEWER, restoration_query())
        self.assertEqual(first["reported_peak_mm"], 3140)
        self.assertEqual(first["evidenced_stations"], 8)
        self.assertEqual(first["line_height_mm"], 3100)

        # 正式撤回最高原报并发布，墓碑进入新一代快照。
        self.edit("ingest", {"events": [{"id": PEAK_ID, "sequence": 2, "withdrawn": True}]}, "withdraw")
        withdrawn = self.edit("publish", {"revision": 1, "expected_generation": before}, "withdraw-pub")["generation"]
        self.assertGreater(withdrawn, before)
        after = self.catalog.restore(VIEWER, restoration_query())
        self.assertEqual(after["reported_peak_mm"], 3100)
        self.assertEqual(after["line_height_mm"], 3100)
        self.assertEqual(after["evidenced_stations"], 7)
        self.assertNotIn(PEAK_ID, [item["id"] for item in after["items"]])

        # 晚到的旧记录（旧 sequence）不能把撤回的公告带回。
        stale = self.edit("ingest", {"events": [
            {"id": PEAK_ID, "sequence": 1, "record": next(
                row for row in station_records() if row["id"] == PEAK_ID)}]}, "late-old")
        self.assertEqual(stale["stale"], [PEAK_ID])
        republished = self.edit("publish", {"revision": 1, "expected_generation": withdrawn}, "late-pub")["generation"]
        again = self.catalog.restore(VIEWER, restoration_query())
        self.assertEqual(again["reported_peak_mm"], 3100)
        self.assertEqual(again["evidenced_stations"], 7)
        with self.catalog.store.transaction() as db:
            self.assertNotIn(PEAK_ID, [row[0] for row in rows_at_head(db)])

    def test_sensor_replacement_keeps_the_historical_draft_intact(self):
        generation = self.publish_records(station_records(), "scene")["generation"]
        # 第 420 分钟逐站换表，八站全部换完。
        for index, station in enumerate(STATIONS, start=1):
            self.edit("operate", {
                "command": "replace_sensor",
                "payload": {"station": station, "epoch": 1, "minute": 420, "serial": f"SN-{station}-2"},
                "expected_generation": generation}, f"replace-{station}")
            generation += 1
        result = self.catalog.restore(VIEWER, restoration_query())
        # 当年底稿不随换表改变：第 410 分钟仍八站有据、峰值与展线照旧。
        self.assertEqual(result["evidenced_stations"], 8)
        self.assertEqual(result["reported_peak_mm"], 3140)
        self.assertEqual(result["line_height_mm"], 3100)

    def test_replayed_replacement_retry_does_not_change_restoration(self):
        generation = self.publish_records(station_records(), "scene")["generation"]
        payload = {
            "command": "replace_sensor",
            "payload": {"station": STATIONS[0], "epoch": 1, "minute": 420, "serial": "SN-S1-2"},
            "expected_generation": generation}
        first = self.edit("operate", payload, "retry-key")
        replayed = self.edit("operate", payload, "retry-key")
        self.assertEqual(replayed, first)
        result = self.catalog.restore(VIEWER, restoration_query())
        self.assertEqual(result["evidenced_stations"], 8)
        self.assertEqual(result["line_height_mm"], 3100)

    def test_wrong_purpose_is_structurally_rejected(self):
        self.publish_records(station_records(), "scene")
        with self.assertRaises(BusinessError):
            self.catalog.restore(VIEWER, {"reach": REACH, "minute": MINUTE})

    def test_concurrent_restorations_finish_under_300ms_and_share_snapshot_semantics(self):
        self.publish_records(station_records(), "scene")
        workers = 4
        gate = Barrier(workers)

        def query(_):
            gate.wait(timeout=5)
            start = perf_counter()
            result = self.catalog.restore(VIEWER, restoration_query())
            return result, (perf_counter() - start) * 1000

        with ThreadPoolExecutor(max_workers=workers) as pool:
            outcomes = list(pool.map(query, range(workers)))
        results, latencies = zip(*outcomes)
        self.assertTrue(all(latency < 300 for latency in latencies), latencies)
        self.assertTrue(all(
            (result["reported_peak_mm"], result["evidenced_stations"], result["line_height_mm"]) ==
            (3140, 8, 3100) for result in results))
        self.assertEqual(len({result["generation"] for result in results}), 1)

    def test_concurrent_queries_see_one_full_snapshot_around_withdrawal(self):
        generation = self.publish_records(station_records(), "scene")["generation"]
        workers = 4
        gate = Barrier(workers)

        def mixed(worker):
            gate.wait(timeout=5)
            if worker == 0:
                self.edit("ingest", {"events": [{"id": PEAK_ID, "sequence": 2, "withdrawn": True}]}, "withdraw")
                self.edit("publish", {"revision": 1, "expected_generation": generation}, "withdraw-pub")
                return None
            return self.catalog.restore(VIEWER, restoration_query())

        with ThreadPoolExecutor(max_workers=workers) as pool:
            outcomes = list(pool.map(mixed, range(workers)))
        for result in outcomes:
            if result is None:
                continue
            # 每次只能拿到撤回前（8 站/3140）或撤回后（7 站/3100）的整份结果，不允许混合。
            pair = (result["evidenced_stations"], result["reported_peak_mm"], result["line_height_mm"])
            self.assertIn(pair, [(8, 3140, 3100), (7, 3100, 3100)])
