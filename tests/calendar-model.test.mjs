import { strict as assert } from "node:assert";
import test from "node:test";
import {
  boundary, dayKey, eventMilestones, eventTopics, filterEvents, groupByDate, nextMilestone, participation,
} from "../site/event-model.js";

const now = Date.parse("2026-12-04T09:00:00Z");

test("a submission deadline alone does not imply open applications", () => {
  assert.equal(participation({ status: "open", submission_deadline: "2026-12-05" }, now), "unknown");
  assert.equal(participation({ status: "open", application_deadline: "2026-12-03" }, now), "closed");
  assert.equal(participation({ status: "scheduled", event_start: "2026-12-04T09:00:00+09:00" }, now), "unknown");
});

test("application windows respect their published times in Seoul", () => {
  assert.equal(dayKey("2026-12-04T17:00:00Z"), "2026-12-05");
  assert.equal(boundary("2026-12-04", true), Date.parse("2026-12-04T14:59:59.999Z"));
  assert.equal(participation({ status: "open", application_start: "2026-12-05", application_deadline: "2026-12-10" }, now), "upcoming");
  assert.equal(participation({ status: "open", application_deadline: "2026-12-04" }, now), "open");
  assert.equal(participation({ status: "open", application_deadline: "2026-12-04T14:30:00+09:00", event_end: "2026-12-10" }, now), "closed");
});

test("hosting and regional eligibility are independent filters", () => {
  const events = [
    { id: "local", title: "로봇 해커톤", country: "KR" },
    { id: "remote", title: "AI 에이전트 챌린지", mode: "online", korea_eligible: true },
    { id: "both", title: "비전 AI 경진대회", country: "KR", korea_eligible: true },
  ];
  assert.deepEqual(filterEvents(events, { country: "KR" }, "", "", now).map((event) => event.id), ["local", "both"]);
  assert.deepEqual(filterEvents(events, { eligibility: "kr" }, "", "", now).map((event) => event.id), ["remote", "both"]);
  assert.deepEqual(filterEvents(events, { country: "KR", eligibility: "kr" }, "", "", now).map((event) => event.id), ["both"]);
  assert.deepEqual(eventTopics({ title: "AI 해커톤" }), []);
  assert.deepEqual(eventTopics({ title: "비전 AI와 자율드론 챌린지" }), ["vision", "robotics"]);
});

test("a day counts an event once and keeps its different deadlines", () => {
  const event = { id: "example", title: "Example", application_deadline: "2026-12-04", submission_deadline: "2026-12-04" };
  const day = groupByDate([event], "").get("2026-12-04");
  assert.equal(day.size, 1);
  assert.deepEqual(day.get(event.id).items.map((item) => item.stage), ["application", "submission"]);
  assert.equal(groupByDate([event], "event").size, 0);
});

test("the deadline view omits event dates and retains both kinds of deadline", () => {
  const day = "2026-12-04";
  const contest = { id: "contest", title: "Contest", application_deadline: day, submission_deadline: day, event_start: day };
  const meetup = { id: "meetup", title: "Meetup", event_start: day };
  assert.deepEqual(filterEvents([contest, meetup], {}, "deadlines", "", now), [contest]);
  const rows = groupByDate([contest, meetup], "deadlines").get(day);
  assert.equal(rows.size, 1);
  assert.deepEqual(rows.get(contest.id).items.map((item) => item.stage), ["application", "submission"]);
  assert.equal(nextMilestone(meetup, now, "", "deadlines"), undefined);
  assert.equal(groupByDate([contest, meetup], "event").get(day).size, 2);
});

test("registration, submissions, and both same-day event dates stay separate", () => {
  const contest = {
    id: "contest", title: "Contest",
    application_start: "2026-12-04", application_deadline: "2026-12-08",
    submission_start: "2026-12-09", submission_deadline: "2026-12-11",
    event_start: "2026-12-10T10:00:00+09:00", event_end: "2026-12-10T16:00:00+09:00",
  };
  const all = groupByDate([contest], "");
  assert.equal(all.get("2026-12-04").get(contest.id).items[0].label, "접수 시작");
  assert.equal(all.get("2026-12-09").get(contest.id).items[0].label, "제출 시작");
  assert.equal(all.get("2026-12-10").size, 1);
  assert.deepEqual(all.get("2026-12-10").get(contest.id).items.map(({ label }) => label), ["행사 시작", "행사 종료"]);
  assert.deepEqual([...groupByDate([contest], "deadlines").keys()], ["2026-12-08", "2026-12-11"]);
  assert.deepEqual([...groupByDate([contest], "submission_opening").keys()], ["2026-12-09"]);
  assert.equal(eventMilestones(contest).length, 6);
});

test("search handles full-width text and differences in punctuation", () => {
  const event = { id: "example", title: "K-water AI·데이터 경진대회" };
  assert.deepEqual(filterEvents([event], {}, "", "Ｋ water ＡＩ 데이터", now), [event]);
  assert.deepEqual(filterEvents([event], {}, "", "K-WATER AI", now), [event]);
  assert.deepEqual(filterEvents([event], {}, "", "K-water 로봇", now), []);
});

test("the submission calendar and list use the first deadline without hiding the final", () => {
  const first = "2027-01-04T10:00:00+09:00";
  const final = "2027-01-23T10:00:00+09:00";
  const event = {
    id: "multi-stage", application_deadline: first, entry_submission_deadline: first, submission_deadline: final,
  };
  const before = Date.parse(first) - 1000;
  const after = Date.parse(first) + 1000;

  const days = groupByDate([event], "submission");
  assert.deepEqual([...days.keys()], ["2027-01-04", "2027-01-23"]);
  assert.equal(days.get("2027-01-04").get(event.id).items[0].label, "1차 제출 마감");
  assert.equal(days.get("2027-01-23").get(event.id).items[0].label, "최종 제출 마감");
  assert.equal(nextMilestone(event, before, "submission_deadline").value, first);
  assert.equal(nextMilestone(event, after, "submission_deadline").value, final);
  assert.equal(participation(event, after), "closed");
  assert.equal(nextMilestone({ submission_deadline: final }, before, "submission_deadline").label, "제출 마감");
});
