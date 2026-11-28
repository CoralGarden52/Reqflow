import { test } from "node:test";
import assert from "node:assert/strict";
import { calendarRange, droppedDates, timelineRange } from "./project-planning.mjs";

test("all-day events preserve inclusive due dates across month and year boundaries", () => {
  const event = calendarRange({ item_id: "t", title: "交付", start_date: "2026-12-30", due_date: "2026-12-31" });
  assert.equal(event.end, "2027-01-01");
  assert.deepEqual(droppedDates("2027-01-01", "2027-01-03"), { start_date: "2027-01-01", due_date: "2027-01-02" });
  assert.equal(calendarRange({ start_date: null, due_date: null }), null);
});

test("timeline clips multi-month tasks and keeps undated tasks outside the grid", () => {
  assert.deepEqual(timelineRange({ start_date: "2026-10-28", due_date: "2026-12-03" }, "2026-11"), { column: 2, span: 30 });
  assert.equal(timelineRange({ start_date: "2026-12-01", due_date: "2026-12-03" }, "2026-11"), null);
  assert.equal(timelineRange({ start_date: null, due_date: null }, "2026-11"), null);
});
