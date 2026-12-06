import {
  zone, stages, milestones, kinds, modes, scales, statuses, eligibilityLabels, topics,
  dayKey, utcDay, utcKey, monthKey, countryName, moveDay, boundary, participation,
  eligibleRegion, eventTopics, filterEvents, groupByDate, nextMilestone, matchesStage,
} from "./event-model.js";

const $ = (id) => document.getElementById(id);
const fields = {
  status: statuses, kind: kinds, topic: Object.fromEntries(Object.entries(topics).map(([key, [label]]) => [key, label])),
  mode: modes, country: {}, eligibility: eligibilityLabels, scale: scales,
};
fields.topic.unknown = "주제 미확인";
const params = new URLSearchParams(location.search);
const views = ["timeline", "calendar", "list"];
const sorts = [...$("sort").options].map((option) => option.value);
const fullDay = new Intl.DateTimeFormat("ko-KR", { timeZone: "UTC", month: "long", day: "numeric", weekday: "long" });
const weekDay = new Intl.DateTimeFormat("ko-KR", { timeZone: "UTC", weekday: "short" });
const updatedFormat = new Intl.DateTimeFormat("ko-KR", { timeZone: zone, month: "long", day: "numeric" });
const detailDate = new Intl.DateTimeFormat("ko-KR", { timeZone: zone, dateStyle: "medium", timeStyle: "short" });
const clock = new Intl.DateTimeFormat("ko-KR", { timeZone: zone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

function validDay(value) {
  return /^\d{4}-\d{2}-\d{2}$/.test(value || "") && Number.isFinite(+utcDay(value)) && utcKey(utcDay(value)) === value;
}

const current = dayKey(Date.now());
const selected = validDay(params.get("date")) ? params.get("date") : current;
const initialStage = params.get("stage");
const initialView = views.includes(params.get("view")) ? params.get("view") : "timeline";
const defaultStage = (view) => view === "list" ? "" : "deadlines";
const compact = matchMedia("(max-width: 720px)");
const state = {
  events: [],
  loading: true,
  failed: false,
  current,
  selected,
  view: initialView,
  stage: initialStage === "all" ? "" : initialStage === "deadlines" || Object.hasOwn(stages, initialStage)
    ? initialStage : defaultStage(initialView),
};
let openTooltip;
const svgNamespace = "http://www.w3.org/2000/svg";
const milestoneIcons = {
  application_deadline: "application-deadline",
  submission_deadline: "submission-deadline",
  event_start: "event-start",
  event_end: "event-end",
};

function node(tag, text = "", className = "") {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function dateStamp(value) {
  const date = utcDay(dayKey(value));
  return String(date.getUTCMonth() + 1).padStart(2, "0") + "." + String(date.getUTCDate()).padStart(2, "0");
}

function formatDate(value) {
  return value.length === 10 ? fullDay.format(utcDay(value)) : detailDate.format(new Date(value));
}

function timeNode(value, label = formatDate(value)) {
  const time = node("time", label);
  time.dateTime = value;
  return time;
}

function fillSelect(select, options, value = "") {
  for (const [key, label] of Object.entries(options)) {
    const option = node("option", label);
    option.value = key;
    select.append(option);
  }
  if (Object.hasOwn(options, value)) select.value = value;
}

for (const [name, options] of Object.entries(fields)) fillSelect($(name), options, params.get(name));
$("search").value = params.get("q") || "";
if (sorts.includes(params.get("sort"))) $("sort").value = params.get("sort");
$("date-picker").open = !compact.matches;
$("eligibility-picker").open = Boolean($("eligibility").value);
compact.addEventListener("change", () => { $("date-picker").open = !compact.matches; });

function syncLocation() {
  const url = new URL(location.href);
  const values = {
    view: state.view === "timeline" ? "" : state.view,
    date: state.selected === state.current ? "" : state.selected,
    from: "",
    stage: state.stage === defaultStage(state.view) ? "" : state.stage || "all",
    q: $("search").value.trim(),
    sort: $("sort").value === "next" ? "" : $("sort").value,
  };
  for (const name of Object.keys(fields)) values[name] = $(name).value;
  for (const [name, value] of Object.entries(values)) {
    if (value) url.searchParams.set(name, value);
    else url.searchParams.delete(name);
  }
  if (url.href !== location.href) history.replaceState(null, "", url);
}

function safeLink(url, label, className) {
  try {
    if (new URL(url).protocol !== "https:") return null;
    const anchor = node("a", label, className);
    anchor.href = url;
    anchor.target = "_blank";
    anchor.rel = "noopener noreferrer";
    return anchor;
  } catch {
    return null;
  }
}

function stageTag(label, stage) {
  return node("span", label, "stage-tag " + stage);
}

function showDetails(event) {
  const status = participation(event, Date.now());
  $("detail-title").textContent = event.title;
  $("detail-host").textContent = event.organizer || "";
  $("detail-host").hidden = !event.organizer;
  $("detail-type").replaceChildren(
    node("span", kinds[event.kind], "meta-tag"),
    node("span", statuses[status], "status-tag " + status),
  );
  const schedule = milestones.filter(([field]) => event[field]).map(([field, label, stage]) => {
    const row = node("div", "", "detail-date");
    row.append(stageTag(label, stage), timeNode(event[field]));
    return row;
  });
  $("detail-schedule").replaceChildren(...schedule);
  $("detail-schedule").hidden = !schedule.length;
  const topic = eventTopics(event).map((name) => topics[name][0]).join(" · ");
  const facts = [
    ["참가 방식", modes[event.mode]],
    ["개최 국가", event.country && countryName(event.country)],
    ["장소", event.location],
    ["참가 지역 조건", event.korea_eligible === true ? "한국 대상 명시" : event.eligible_regions],
    ["참가 자격", event.eligibility],
    ["기술 주제", topic],
    ["대회 규모", scales[event.scale]],
    ["상금·혜택", event.prize === "$0" ? "" : event.prize],
    ["공개 참가 등록 수", event.participants > 0 ? event.participants.toLocaleString("ko-KR") : ""],
    ["마지막 확인", event.last_verified],
  ];
  $("detail-fields").replaceChildren(...facts.filter(([, value]) => value).flatMap(([label, value]) => [node("dt", label), node("dd", value)]));
  $("detail-links").replaceChildren(...[
    safeLink(event.official_url, "공식 공고 ↗", "primary-link"),
    event.discovery_url && event.discovery_url !== event.official_url ? safeLink(event.discovery_url, "발견 출처 ↗", "source-link") : null,
  ].filter(Boolean));
  $("detail").showModal();
}

function eventButton(event, className) {
  const button = node("button", "", className);
  button.type = "button";
  button.addEventListener("click", () => showDetails(event));
  return button;
}

function renderActiveFilters() {
  const active = Object.keys(fields).filter((name) => $(name).value);
  $("active-filter-row").hidden = !active.length && state.stage === defaultStage(state.view) && !$("search").value.trim();
  $("active-filters").replaceChildren(...active.map((name) => {
    const label = $(name).selectedOptions[0].textContent;
    const chip = node("button", label + " ×", "filter-chip");
    chip.type = "button";
    chip.setAttribute("aria-label", label + " 필터 해제");
    chip.addEventListener("click", () => { $(name).value = ""; render(); $(name).focus(); });
    return chip;
  }));
  for (const button of $("stage-filters").querySelectorAll("button")) {
    const stage = button.dataset.stage;
    button.setAttribute("aria-pressed", String(stage === state.stage));
    if (stage === "") button.hidden = state.view !== "list" && state.stage !== "";
    if (stage === "deadlines") button.hidden = state.view === "list" && state.stage !== "deadlines";
  }
}

function dayButton(day, count, className) {
  const button = node("button", "", className);
  button.type = "button";
  button.dataset.day = day;
  button.setAttribute("aria-label", fullDay.format(utcDay(day)) + " · 대회 " + count + "건");
  button.setAttribute("aria-pressed", String(day === state.selected));
  button.tabIndex = day === state.selected ? 0 : -1;
  if (day === state.current) button.setAttribute("aria-current", "date");
  button.addEventListener("click", () => {
    selectDay(day, button.closest("#mini-days, #days").id);
    if (compact.matches && state.view === "calendar") $("agenda-title").scrollIntoView({ block: "nearest" });
  });
  return button;
}

function renderMiniCalendar(groups) {
  const first = monthKey(state.selected) + "-01";
  const after = moveMonth(first, 1);
  const total = Math.round((utcDay(after) - utcDay(first)) / 86400000);
  const offset = utcDay(first).getUTCDay();
  const cells = Array.from({ length: offset }, () => node("span"));
  for (let index = 0; index < total; index += 1) {
    const day = moveDay(first, index);
    const count = groups.get(day)?.size || 0;
    const button = dayButton(day, count, "mini-day");
    button.textContent = String(index + 1);
    if (count) button.dataset.hasEvents = "true";
    cells.push(button);
  }
  $("mini-days").replaceChildren(...cells);
  const date = utcDay(first);
  $("mini-month").textContent = date.getUTCFullYear() + "년 " + (date.getUTCMonth() + 1) + "월";
  $("today-date").replaceWith(labelledDate(state.current, "today-date"));
  $("selected-date").replaceWith(labelledDate(state.selected, "selected-date"));
  $("picker-label").textContent = "날짜 선택 · " + fullDay.format(utcDay(state.selected));
}

function labelledDate(day, id) {
  const value = timeNode(day, day.split("-").join(". ") + " (" + weekDay.format(utcDay(day)) + ")");
  value.id = id;
  return value;
}

function dateRows(groups, day) {
  const now = Date.now();
  const rank = ({ event, items }) => {
    const times = items.map((item) => boundary(item.value, true));
    const next = times.filter((time) => time >= now);
    const active = next.length && !["ended", "cancelled"].includes(participation(event, now));
    return [active ? 0 : 1, Math.min(...(active ? next : times))];
  };
  return [...(groups.get(day)?.values() || [])].map((row) => ({ ...row, rank: rank(row) }))
    .sort((a, b) => a.rank[0] - b.rank[0] || a.rank[1] - b.rank[1] || a.event.title.localeCompare(b.event.title, "ko"));
}

function rowCard(event, items, className) {
  const row = eventButton(event, className);
  const details = node("span", "", "card-text");
  const labels = node("span", "", "card-labels");
  const status = participation(event, Date.now());
  for (const item of items) {
    const time = item.value.length > 10 ? " " + clock.format(new Date(item.value)) : "";
    labels.append(stageTag(item.label + time, item.stage));
  }
  if (!items.length) labels.append(node("span", kinds[event.kind], "meta-tag"));
  if (["open", "cancelled", "ended"].includes(status)) labels.append(node("span", statuses[status], "status-tag " + status));
  const context = [kinds[event.kind], modes[event.mode], event.country && countryName(event.country), event.organizer || event.source]
    .filter(Boolean).join(" · ");
  details.append(labels, node("strong", event.title, "card-title"), node("span", context, "card-meta"));
  row.append(details);
  const arrow = node("span", "", "card-chevron");
  arrow.setAttribute("aria-hidden", "true");
  row.append(arrow);
  return row;
}

function renderTimeline(groups) {
  const byTime = (a, b) => boundary(a.value, true) - boundary(b.value, true);
  const rows = [...(groups.get(state.selected)?.values() || [])].map(({ event, items }) => ({
    event, items: [...items].sort(byTime),
  })).sort((a, b) => byTime(a.items[0], b.items[0]) || a.event.title.localeCompare(b.event.title, "ko"));

  $("month").textContent = fullDay.format(utcDay(state.selected));
  const items = rows.flatMap((row) => row.items);
  const deadlineCount = items.filter((item) => item.stage !== "event").length;
  const eventCount = items.length - deadlineCount;
  const counts = [rows.length + "개 대회"];
  if (state.stage !== "event") counts.push("마감 " + deadlineCount + "건");
  if (eventCount || state.stage === "event") counts.push("행사 일정 " + eventCount + "건");
  $("count").textContent = counts.join(" · ");
  $("timeline").replaceChildren(...(rows.length ? rows.map(timelineRow) : [
    node("p", "선택한 날짜에 해당하는 일정이 없습니다.", "message"),
  ]));
  return rows.length;
}

function timelineRow({ event, items }) {
  const row = node("article", "", "timeline-row");
  const start = items[0].value;
  const hour = node("span", "", "time-column");
  if (start.length === 10) {
    hour.append(timeNode(start, "시각 미공개"));
  } else {
    hour.append(timeNode(start, clock.format(new Date(start))), node("small", "KST"));
  }
  const kind = node("span", "", "kind-column");
  kind.append(node("span", event.kind === "competition" ? "경진대회" : kinds[event.kind], "meta-tag"));
  const title = eventButton(event, "row-title");
  title.textContent = event.title;
  title.setAttribute("aria-haspopup", "dialog");
  const metadata = node("div", "", "meta-column");
  const schedule = node("div", "", "info-group");
  const facts = node("div", "", "info-group");
  for (const item of items) {
    const time = item.value.length === 10 ? "시각 미공개" : clock.format(new Date(item.value)) + " KST";
    schedule.append(infoIcon(event.id, item.field, milestoneIcons[item.field], item.label, item.label + " · " + time, true));
  }
  const scale = Object.hasOwn(scales, event.scale) ? event.scale : "unknown";
  const mode = Object.hasOwn(modes, event.mode) ? event.mode : "unknown";
  facts.append(
    infoIcon(event.id, "scale", "scale-" + scale, "대회 규모", scales[scale]),
    infoIcon(event.id, "mode", "mode-" + mode, "참가 방식", modes[mode]),
    infoIcon(event.id, "country", event.country ? "country-confirmed" : "country-unknown", "개최 국가", countryName(event.country)),
  );
  metadata.append(schedule, facts);
  row.append(hour, kind, title, metadata);
  return row;
}

function closeTooltip() {
  if (!openTooltip) return;
  openTooltip.hidden = true;
  openTooltip = null;
}

function infoIcon(eventId, field, icon, label, text, schedule = false) {
  const item = node("span", "", "info-item");
  const trigger = node("button", "", "info-button" + (schedule ? " schedule-icon" : ""));
  trigger.type = "button";
  trigger.setAttribute("aria-label", label);
  const glyph = document.createElementNS(svgNamespace, "svg");
  glyph.classList.add("timeline-icon");
  glyph.setAttribute("viewBox", "0 0 24 24");
  glyph.setAttribute("aria-hidden", "true");
  glyph.setAttribute("focusable", "false");
  const use = document.createElementNS(svgNamespace, "use");
  use.setAttribute("href", "./art/timeline-icons.svg#" + icon);
  glyph.append(use);
  trigger.append(glyph);

  const tooltip = node("span", text, "info-tooltip");
  tooltip.id = "info-" + eventId + "-" + field;
  tooltip.setAttribute("role", "tooltip");
  tooltip.hidden = true;
  trigger.setAttribute("aria-describedby", tooltip.id);
  item.append(trigger, tooltip);

  function show() {
    if (openTooltip === tooltip) return;
    closeTooltip();
    tooltip.style.removeProperty("--tooltip-shift");
    tooltip.hidden = false;
    const { left, right } = tooltip.getBoundingClientRect();
    const edge = document.documentElement.clientWidth - 8;
    const shift = left < 8 ? 8 - left : right > edge ? edge - right : 0;
    tooltip.style.setProperty("--tooltip-shift", shift + "px");
    openTooltip = tooltip;
  }
  const hide = () => { if (openTooltip === tooltip) closeTooltip(); };
  item.addEventListener("pointerenter", (event) => { if (event.pointerType === "mouse") show(); });
  item.addEventListener("pointerleave", (event) => {
    if (event.pointerType === "mouse" && !trigger.matches(":focus-visible")) hide();
  });
  trigger.addEventListener("focus", () => { if (trigger.matches(":focus-visible")) show(); });
  trigger.addEventListener("blur", hide);
  trigger.addEventListener("click", (event) => {
    if (event.pointerType === "touch" && openTooltip === tooltip) hide();
    else show();
  });
  return item;
}

function renderCalendar(groups) {
  const first = monthKey(state.selected) + "-01";
  const start = moveDay(first, -utcDay(first).getUTCDay());
  const end = moveMonth(first, 1);
  const count = Math.ceil((utcDay(end) - utcDay(start)) / (86400000 * 7)) * 7;
  const cells = Array.from({ length: count }, (_, index) => {
    const day = moveDay(start, index);
    const date = utcDay(day);
    const rows = dateRows(groups, day);
    const cell = node("div", "", "day");
    cell.classList.toggle("outside", monthKey(day) !== monthKey(first));
    cell.classList.toggle("selected", day === state.selected);
    const button = dayButton(day, rows.length, "day-button");
    button.textContent = date.getUTCDate();
    cell.append(button);
    const marks = node("div", "", "calendar-marks");
    marks.setAttribute("aria-hidden", "true");
    const kindsForDay = new Set(rows.flatMap(({ items }) => items.map((item) => item.stage)));
    for (const stage of kindsForDay) marks.append(node("i", "", stage));
    if (rows.length > 2) marks.append(node("span", "+" + (rows.length - 2)));
    if (rows.length) cell.append(marks);
    for (const { event, items } of rows.slice(0, 2)) {
      const chip = eventButton(event, "chip " + items[0].stage);
      chip.textContent = event.title;
      chip.title = items.map((item) => item.label).join(" · ") + " | " + event.title;
      chip.setAttribute("aria-label", chip.title);
      cell.append(chip);
    }
    if (rows.length > 2) {
      const more = node("button", "+" + (rows.length - 2) + "건", "more");
      more.type = "button";
      more.setAttribute("aria-label", fullDay.format(date) + " 일정 " + rows.length + "건 모두 보기");
      more.addEventListener("click", () => { selectDay(day); $("agenda-title").focus({ preventScroll: true }); $("agenda-title").scrollIntoView({ block: "nearest" }); });
      cell.append(more);
    }
    return cell;
  });
  $("days").replaceChildren(...cells);
  $("agenda-date").textContent = fullDay.format(utcDay(state.selected));
  const rows = dateRows(groups, state.selected);
  $("agenda-items").replaceChildren(...(rows.length ? rows.map(({ event, items }) => rowCard(event, items, "agenda-card")) :
    [node("p", "선택한 날짜에 해당하는 일정이 없습니다.", "message")]));
}

function renderList(events) {
  const now = Date.now();
  const rule = $("sort").value;
  const field = rule === "next" || rule === "name" ? "" : rule;
  const rows = events.map((event) => ({ event, item: nextMilestone(event, now, field, state.stage) }));
  const instant = (item) => item ? boundary(item.value, item.stage !== "event") : Infinity;
  rows.sort((a, b) => {
    if (rule !== "name") {
      const aTime = instant(a.item);
      const bTime = instant(b.item);
      const aRank = a.item ? (aTime >= now ? 0 : 1) : 2;
      const bRank = b.item ? (bTime >= now ? 0 : 1) : 2;
      if (aRank !== bRank) return aRank - bRank;
      if (aTime !== bTime) return aRank === 1 ? bTime - aTime : aTime - bTime;
    }
    return a.event.title.localeCompare(b.event.title, "ko");
  });
  $("list").replaceChildren(...(rows.length ? rows.map(({ event, item }) => {
    const row = rowCard(event, item ? [{ ...item, label: dateStamp(item.value) + " · " + item.label }] : [], "list-row");
    return row;
  }) : [node("p", "선택한 필터에 맞는 대회가 없습니다.", "message")]));
}

function moveMonth(day, amount) {
  const date = utcDay(day);
  date.setUTCDate(1);
  date.setUTCMonth(date.getUTCMonth() + amount);
  return utcKey(date);
}

function render(focusDay = "", calendarId = "mini-days") {
  closeTooltip();
  renderActiveFilters();
  for (const button of document.querySelectorAll("button[data-view]")) {
    button.setAttribute("aria-pressed", String(button.dataset.view === state.view));
  }
  $("workspace").dataset.view = state.view;
  $("month-rail").hidden = state.view === "list";
  $("sort-control").hidden = state.view !== "list";
  $("month").textContent = fullDay.format(utcDay(state.selected));

  const ready = !state.loading && !state.failed;
  $("loading").hidden = !state.loading;
  $("load-error").hidden = !state.failed;
  $("timeline").hidden = !ready || state.view !== "timeline";
  $("calendar-workspace").hidden = !ready || state.view !== "calendar";
  $("list").hidden = !ready || state.view !== "list";
  $("range-hint").hidden = true;
  if (!ready) {
    if (state.view !== "list") renderMiniCalendar(new Map());
    return;
  }

  const selectedFilters = Object.fromEntries(Object.keys(fields).map((name) => [name, $(name).value]));
  const events = filterEvents(state.events, selectedFilters, state.stage, $("search").value, Date.now());
  const groups = state.view === "list" ? null : groupByDate(events, state.stage);
  if (groups) renderMiniCalendar(groups);
  let count = events.length;

  if (state.view === "timeline") {
    count = renderTimeline(groups);
  } else if (state.view === "calendar") {
    const start = monthKey(state.selected) + "-01";
    $("month").textContent = $("mini-month").textContent;
    count = distinctCount(groups, start, moveDay(moveMonth(start, 1), -1));
    renderCalendar(groups);
  } else {
    $("month").textContent = "전체 기간";
    for (const option of $("sort").options) {
      const milestone = milestones.find(([field]) => field === option.value);
      option.disabled = Boolean(milestone && !matchesStage(milestone[2], state.stage));
    }
    if ($("sort").selectedOptions[0]?.disabled) $("sort").value = "next";
    renderList(events);
  }
  if (state.view !== "timeline") $("count").textContent = count + "개 대회";
  if (!count && events.length) {
    $("range-hint-text").textContent = "다른 날짜에 조건에 맞는 대회가 " + events.length + "개 있습니다.";
    $("range-hint").hidden = false;
  }
  if (focusDay) $(calendarId).querySelector('[data-day="' + focusDay + '"]')?.focus({ preventScroll: true });
  syncLocation();
}

function distinctCount(groups, from, to) {
  const ids = new Set();
  for (const [day, rows] of groups) if (day >= from && day <= to) {
    for (const id of rows.keys()) ids.add(id);
  }
  return ids.size;
}

function selectDay(day, calendarId = "") {
  state.selected = day;
  render(calendarId ? day : "", calendarId);
}

function changeView(view) {
  if (state.stage === defaultStage(state.view)) state.stage = defaultStage(view);
  state.view = view;
  render();
}

function movePeriod(offset) {
  const first = moveMonth(state.selected, offset);
  const length = utcDay(moveDay(moveMonth(first, 1), -1)).getUTCDate();
  selectDay(moveDay(first, Math.min(utcDay(state.selected).getUTCDate(), length) - 1));
}

function calendarKeys(event) {
  if (!event.target.dataset.day) return;
  const offsets = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
  if (!Object.hasOwn(offsets, event.key)) return;
  event.preventDefault();
  selectDay(moveDay(event.target.dataset.day, offsets[event.key]), event.currentTarget.id);
}

$("mini-days").addEventListener("keydown", calendarKeys);
$("days").addEventListener("keydown", calendarKeys);
$("prev").addEventListener("click", () => movePeriod(-1));
$("next").addEventListener("click", () => movePeriod(1));
$("today").addEventListener("click", () => selectDay(state.current));
for (const button of document.querySelectorAll("button[data-view]")) {
  button.addEventListener("click", () => changeView(button.dataset.view));
}
for (const button of $("stage-filters").querySelectorAll("button")) {
  button.addEventListener("click", () => { state.stage = button.dataset.stage; render(); });
}
$("help").addEventListener("click", () => $("guide").showModal());
$("search").addEventListener("input", () => render());
$("sort").addEventListener("change", () => render());
$("filters").addEventListener("submit", (event) => event.preventDefault());
$("filters").addEventListener("input", () => render());
$("reset").addEventListener("click", () => {
  $("search").value = "";
  for (const name of Object.keys(fields)) $(name).value = "";
  state.stage = defaultStage(state.view);
  render();
  $("search").focus();
});
$("detail").addEventListener("click", (event) => {
  if (event.target !== $("detail")) return;
  const { top, bottom, left, right } = $("detail").getBoundingClientRect();
  if (event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom) $("detail").close();
});
$("retry").addEventListener("click", () => loadCatalogue());
$("show-matches").addEventListener("click", () => { changeView("list"); $("list-view").focus(); });
document.addEventListener("pointerdown", (event) => {
  if (!event.target.closest(".info-item")) closeTooltip();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && openTooltip) closeTooltip();
});

async function loadCatalogue() {
  state.loading = true;
  state.failed = false;
  render();
  try {
    const response = await fetch("./events.json");
    if (!response.ok) throw new Error("catalogue unavailable");
    const data = await response.json();
    if (!Array.isArray(data.events)) throw new Error("invalid catalogue");
    state.events = data.events;
    const countries = [...new Set(data.events.map((event) => event.country).filter(Boolean))]
      .sort((a, b) => countryName(a).localeCompare(countryName(b), "ko"));
    fillSelect($("country"), Object.fromEntries([...countries.map((code) => [code, countryName(code)]), ["unknown", "개최 국가 미공개"]]), params.get("country"));
    if (data.updated_at && boundary(data.updated_at) !== null) {
      $("updated").textContent = updatedFormat.format(new Date(data.updated_at)) + " 갱신";
      $("updated").title = detailDate.format(new Date(data.updated_at)) + " 갱신 · 한국 표준시";
    }
  } catch {
    state.failed = true;
  }
  state.loading = false;
  render();
}

await loadCatalogue();
