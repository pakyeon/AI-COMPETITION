export const zone = "Asia/Seoul";
export const stages = {
  opening: "접수 시작",
  application: "접수 마감",
  submission_opening: "제출 시작",
  submission: "제출 마감",
};
export const milestones = [
  ["application_start", stages.opening, "opening"],
  ["application_deadline", stages.application, "application"],
  ["submission_start", stages.submission_opening, "submission_opening"],
  ["entry_submission_deadline", "1차 제출 마감", "submission"],
  ["submission_deadline", stages.submission, "submission"],
  ["event_start", "행사 시작", "event"],
  ["event_end", "행사 종료", "event"],
];
export const kinds = { hackathon: "해커톤", competition: "경진대회·공모전", challenge: "챌린지" };
export const modes = { online: "온라인", onsite: "현장 참가", hybrid: "온·오프라인", unknown: "미공개" };
export const scales = { large: "대규모", medium: "중규모", small: "소규모", unknown: "미공개" };
export const statuses = {
  open: "접수 중",
  upcoming: "접수 예정",
  closed: "접수 마감",
  unknown: "접수 정보 미확인",
  ended: "종료",
  cancelled: "취소",
};
export const eligibilityLabels = { kr: "한국 대상 명시", global: "지역 제한 없음", known: "기타 지역 조건", unknown: "지역 조건 미확인" };
export const topics = {
  agents: ["에이전트·LLM", /(?:\b(?:LLM|RAG|AI\s*agents?|language models?|generative AI)\b|생성형\s*AI|언어모델|에이전트|프롬프트)/iu],
  vision: ["비전·영상", /(?:\b(?:computer vision|vision AI|image recognition|video generation)\b|컴퓨터\s*비전|비전\s*AI|영상\s*분석|이미지\s*(?:인식|생성))/iu],
  audio: ["음성·오디오", /(?:\b(?:speech|audio processing|text-to-speech)\b|음성\s*(?:인식|합성|AI)|오디오\s*AI)/iu],
  robotics: ["로봇·피지컬 AI", /(?:\b(?:robotics|robots?|physical AI|autonomous drones?|embodied AI)\b|로봇|피지컬\s*AI|자율\s*(?:드론|주행))/iu],
  data: ["데이터·모델링", /(?:\b(?:datathon|data science|machine learning|model evaluation)\b|데이터톤|데이터\s*분석|머신러닝|기계학습|모델\s*(?:평가|학습))/iu],
};

const datesInSeoul = new Intl.DateTimeFormat("sv-SE", { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit" });
const countryNames = new Intl.DisplayNames("ko", { type: "region" });

export const dayKey = (value) => typeof value === "string" && value.length === 10 ? value : datesInSeoul.format(new Date(value));
export const utcDay = (day) => new Date(day + "T00:00:00Z");
export const utcKey = (date) => date.toISOString().slice(0, 10);
export const monthKey = (day) => day.slice(0, 7);
export const countryName = (code) => /^[A-Z]{2}$/.test(code || "") ? countryNames.of(code) : "미공개";

export function moveDay(day, offset) {
  const date = utcDay(day);
  date.setUTCDate(date.getUTCDate() + offset);
  return utcKey(date);
}

export function boundary(value, end = false) {
  if (!value) return null;
  const instant = Date.parse(value.length === 10 ? value + (end ? "T23:59:59.999+09:00" : "T00:00:00+09:00") : value);
  return Number.isFinite(instant) ? instant : null;
}

export function participation(event, now) {
  if (event.status === "cancelled" || event.status === "ended") return event.status;
  const dates = milestones.map(([field]) => boundary(event[field], true)).filter((date) => date !== null);
  if ((event.submission_deadline || event.event_end) && dates.length && dates.every((date) => date < now)) return "ended";
  const starts = boundary(event.application_start);
  const closes = boundary(event.application_deadline, true);
  if (starts !== null && starts > now) return "upcoming";
  if (closes !== null && closes < now) return "closed";
  if ((closes !== null || starts !== null) && (starts !== null || event.status === "open")) return "open";
  if (closes !== null && event.status === "upcoming") return "upcoming";
  return "unknown";
}

export function eligibleRegion(event) {
  if (event.korea_eligible === true) return "kr";
  const region = (event.eligible_regions || "").trim();
  if (/^(?:전 세계|전세계|지역 제한 없음|worldwide|global|all countries(?: and regions)?)[.!]?$/iu.test(region)) return "global";
  if (!region || /^(?:미공개|미정)$|^(?:not specified|not stated|unknown|unspecified)\b/iu.test(region)) return "unknown";
  return "known";
}

export function eventTopics(event) {
  return Object.keys(topics).filter((topic) => topics[topic][1].test(event.title));
}

export function eventMilestones(event) {
  const result = [];
  for (const [field, label, stage] of milestones) {
    const value = event[field];
    if (boundary(value) === null) continue;
    const day = dayKey(value);
    const milestoneLabel = field === "submission_deadline" && boundary(event.entry_submission_deadline) !== null
      ? "최종 제출 마감" : label;
    result.push({ field, label: milestoneLabel, stage, value, day, event });
  }
  return result;
}

export function milestoneTime(item) {
  return boundary(item.value, item.field.endsWith("_deadline") || item.field === "event_end");
}

export function matchesStage(itemStage, filter) {
  if (!filter) return true;
  if (filter === "deadlines") return itemStage === "application" || itemStage === "submission";
  return itemStage === filter;
}

function searchable(text) {
  return text.normalize("NFKC").toLocaleLowerCase("ko").replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

export function filterEvents(events, filters, stage, query, now) {
  const words = searchable(query).split(" ").filter(Boolean);
  return events.filter((event) => {
    const tags = eventTopics(event);
    const region = eligibleRegion(event);
    const status = participation(event, now);
    const fields = {
      country: event.country || "unknown",
      kind: event.kind || "unknown",
      mode: event.mode || "unknown",
      scale: event.scale || "unknown",
      status,
      eligibility: region,
    };
    if (Object.keys(fields).some((key) => filters[key] && filters[key] !== fields[key])) return false;
    if (filters.topic && !(filters.topic === "unknown" ? !tags.length : tags.includes(filters.topic))) return false;
    if (stage && !eventMilestones(event).some((item) => matchesStage(item.stage, stage))) return false;
    const text = searchable([event.title, event.organizer, event.location, event.source,
      event.country && countryName(event.country), ...tags.map((topic) => topics[topic][0])].filter(Boolean).join(" "));
    return words.every((word) => text.includes(word));
  });
}

export function groupByDate(events, stage) {
  const days = new Map();
  for (const event of events) {
    for (const item of eventMilestones(event)) {
      if (!matchesStage(item.stage, stage)) continue;
      if (!days.has(item.day)) days.set(item.day, new Map());
      const rows = days.get(item.day);
      if (!rows.has(event.id)) rows.set(event.id, { event, items: [] });
      rows.get(event.id).items.push(item);
    }
  }
  return days;
}

export function nextMilestone(event, now, field = "", stage = "") {
  const items = eventMilestones(event).filter((item) => matchesStage(item.stage, stage) && (!field || (field === "submission_deadline" ? item.stage === "submission" : item.field === field)));
  items.sort((a, b) => milestoneTime(a) - milestoneTime(b));
  return items.find((item) => milestoneTime(item) >= now) || items.at(-1);
}
