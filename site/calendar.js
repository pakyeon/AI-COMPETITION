import {
  zone, stages, milestones, kinds, modes, scales, statuses, eligibilityLabels, topics,
  dayKey, utcDay, utcKey, monthKey, countryName, moveDay, boundary, participation,
  eligibleRegion, eventTopics, filterEvents, groupByDate, nextMilestone,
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
const wideLayout = matchMedia("(min-width: 900px)");
const fullDay = new Intl.DateTimeFormat("ko-KR", { timeZone: "UTC", month: "long", day: "numeric", weekday: "long" });
const shortDay = new Intl.DateTimeFormat("ko-KR", { timeZone: "UTC", month: "numeric", day: "numeric" });
const weekDay = new Intl.DateTimeFormat("ko-KR", { timeZone: "UTC", weekday: "short" });
const updatedFormat = new Intl.DateTimeFormat("ko-KR", { timeZone: zone, month: "long", day: "numeric" });
const detailDate = new Intl.DateTimeFormat("ko-KR", { timeZone: zone, dateStyle: "medium", timeStyle: "short" });
const clock = new Intl.DateTimeFormat("ko-KR", { timeZone: zone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

function validDay(value) {
  return /^\d{4}-\d{2}-\d{2}$/.test(value || "") && Number.isFinite(+utcDay(value)) && utcKey(utcDay(value)) === value;
}

const current = dayKey(Date.now());
const selected = validDay(params.get("date")) ? params.get("date") : current;
const from = params.get("from");
const state = {
  events: [],
  posters: {},
  eventId: "",
  order: params.get("order") === "time" ? "time" : "kind",
  loading: true,
  failed: false,
  current,
  selected,
  from: validDay(from) && selected >= from && selected <= moveDay(from, 6) ? from : selected,
  view: views.includes(params.get("view")) ? params.get("view") : "timeline",
  stage: Object.hasOwn(stages, params.get("stage")) ? params.get("stage") : "",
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
$("advanced-filters").hidden = !wideLayout.matches;
$("filter-toggle").setAttribute("aria-expanded", String(wideLayout.matches));

function syncLocation() {
  const url = new URL(location.href);
  const values = {
    view: state.view === "timeline" ? "" : state.view,
    date: state.selected === state.current ? "" : state.selected,
    from: state.view === "timeline" && state.from !== state.selected ? state.from : "",
    order: state.order === "time" ? state.order : "",
    stage: state.stage,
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

function renderPoster(figure, event) {
  const poster = Object.hasOwn(state.posters, event.id) ? state.posters[event.id] : null;
  const image = node("img");
  image.decoding = "async";
  const caption = node("figcaption");
  const fallback = () => {
    const tags = eventTopics(event);
    const cover = tags.includes("robotics") ? "robotics" : tags.some((tag) => ["agents", "vision", "audio"].includes(tag)) ? "computing" :
      ({ hackathon: "hackathon", competition: "competition", challenge: "robotics" })[event.kind] || "computing";
    image.alt = "";
    figure.classList.remove("poster-official");
    image.src = "./art/" + cover + ".webp";
    const topic = tags.map((tag) => topics[tag][0]).join(" · ");
    caption.replaceChildren(node("span", topic || kinds[event.kind]), node("span", "캘린더 제작", "poster-credit"));
    figure.replaceChildren(image, caption);
  };
  if (!poster || !/^posters\/[a-f0-9]{24}\.webp$/.test(poster.file)) {
    fallback();
    return;
  }
  image.addEventListener("error", fallback, { once: true });
  image.src = "./" + poster.file;
  image.alt = event.title + " 공식 포스터";
  const zoom = node("a", "", "poster-zoom");
  zoom.href = image.src;
  zoom.target = "_blank";
  zoom.rel = "noopener";
  zoom.setAttribute("aria-label", event.title + " 포스터 크게 보기");
  zoom.append(image);
  const source = safeLink(poster.source, poster.credit || "이미지 출처", "poster-credit");
  caption.append(node("span", "공식 포스터"));
  if (source) caption.append(source);
  figure.classList.add("poster-official");
  figure.replaceChildren(zoom, caption);
}

function renderDetails(event, container) {
  const fragment = $("event-detail").content.cloneNode(true);
  const field = (name) => fragment.querySelector('[data-detail="' + name + '"]');
  const status = participation(event, Date.now());
  field("title").textContent = event.title;
  if (container === $("modal-content")) field("title").id = "detail-title";
  field("host").textContent = event.organizer || "";
  field("host").hidden = !event.organizer;
  field("type").replaceChildren(
    node("span", kinds[event.kind], "meta-tag"),
    node("span", statuses[status], "status-tag " + status),
  );
  const schedule = milestones.filter(([field]) => event[field]).map(([field, label, stage]) => {
    const row = node("div", "", "detail-date");
    row.append(stageTag(label, stage), timeNode(event[field]));
    return row;
  });
  field("schedule").replaceChildren(...schedule);
  field("schedule").hidden = !schedule.length;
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
  field("fields").replaceChildren(...facts.filter(([, value]) => value).flatMap(([label, value]) => [node("dt", label), node("dd", value)]));
  field("links").replaceChildren(...[
    safeLink(event.official_url, "공식 공고 ↗", "primary-link"),
    event.discovery_url && event.discovery_url !== event.official_url ? safeLink(event.discovery_url, "발견 출처 ↗", "source-link") : null,
  ].filter(Boolean));
  renderPoster(field("poster"), event);
  container.replaceChildren(fragment);
}

function showDetails(event) {
  renderDetails(event, $("modal-content"));
  $("detail").showModal();
}

function eventButton(event, className) {
  const button = node("button", "", className);
  button.type = "button";
  button.addEventListener("click", () => showDetails(event));
  return button;
}

function renderDeadlines() {
  const now = Date.now();
  const items = state.events.filter((event) => !["ended", "cancelled", "closed"].includes(participation(event, now)))
    .filter((event) => boundary(event.application_deadline, true) >= now)
    .sort((a, b) => boundary(a.application_deadline, true) - boundary(b.application_deadline, true))
    .slice(0, 3);
  $("deadline-board").hidden = !items.length;
  $("deadline-items").replaceChildren(...items.map((event) => {
    const button = eventButton(event, "deadline-item");
    button.append(
      timeNode(event.application_deadline, dateStamp(event.application_deadline)),
      node("strong", event.title),
      node("span", "↗", "row-arrow"),
    );
    button.querySelector(".row-arrow").setAttribute("aria-hidden", "true");
    return button;
  }));
}

function renderActiveFilters() {
  const active = Object.keys(fields).filter((name) => $(name).value);
  $("filter-count").hidden = !active.length;
  $("filter-count").textContent = active.length;
  $("active-filter-row").hidden = !active.length && !state.stage && !$("search").value.trim();
  $("active-filters").replaceChildren(...active.map((name) => {
    const label = $(name).selectedOptions[0].textContent;
    const chip = node("button", label + " ×", "filter-chip");
    chip.type = "button";
    chip.setAttribute("aria-label", label + " 필터 해제");
    chip.addEventListener("click", () => { $(name).value = ""; render(); $("filter-toggle").focus(); });
    return chip;
  }));
  for (const button of $("stage-filters").querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.stage === state.stage));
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
  button.addEventListener("click", () => selectDay(day, true, true));
  return button;
}

function renderStrip(groups) {
  $("date-strip").replaceChildren(...Array.from({ length: 7 }, (_, index) => {
    const day = moveDay(state.from, index);
    const date = utcDay(day);
    const count = groups.get(day)?.size || 0;
    const button = dayButton(day, count, "strip-day");
    button.append(
      node("span", weekDay.format(date), "strip-weekday"),
      node("strong", String(date.getUTCDate()), "strip-number"),
      node("span", count ? count + "건" : "–", "strip-count"),
    );
    return button;
  }));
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

function rowCard(event, items, className = "event-card") {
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

function programRow({ event, items }, current, preview) {
  const button = node("button", "", "program-row");
  button.type = "button";
  button.dataset.event = event.id;
  if (wideLayout.matches) button.setAttribute("aria-pressed", String(current));
  else button.setAttribute("aria-haspopup", "dialog");
  const first = items[0].value;
  const time = first.length > 10 ? timeNode(first, clock.format(new Date(first))) : timeNode(first, "시각 미공개");
  time.className = "program-hour";
  const title = node("span", "", "program-event");
  const events = node("span", "", "card-labels");
  for (const item of items) {
    const mark = item.value !== first && item.value.length > 10 ? " " + clock.format(new Date(item.value)) : "";
    events.append(stageTag(item.label + mark, item.stage));
  }
  title.append(node("strong", event.title), events);
  button.append(time, title, node("span", [modes[event.mode], event.country && countryName(event.country), scales[event.scale]]
    .filter(Boolean).join(" · "), "program-meta"));
  button.addEventListener("click", () => {
    state.eventId = event.id;
    if (!wideLayout.matches) {
      showDetails(event);
      return;
    }
    for (const row of $("timeline").querySelectorAll(".program-row")) row.setAttribute("aria-pressed", String(row === button));
    renderDetails(event, preview);
  });
  return button;
}

function renderTimeline(groups) {
  const byTime = (a, b) => boundary(a.value, true) - boundary(b.value, true);
  const rows = [...(groups.get(state.selected)?.values() || [])].map(({ event, items }) => ({
    event, items: [...items].sort(byTime),
  })).sort((a, b) => byTime(a.items[0], b.items[0]) || a.event.title.localeCompare(b.event.title, "ko"));
  $("program-title").textContent = fullDay.format(utcDay(state.selected));
  const marks = rows.flatMap((row) => row.items);
  const deadlines = marks.filter((item) => item.stage !== "event").length;
  const count = [rows.length + "개 대회"];
  if (deadlines) count.push("마감 " + deadlines + "건");
  if (marks.length > deadlines) count.push("행사 일정 " + (marks.length - deadlines) + "건");
  $("program-count").textContent = count.join(" · ");
  const selected = rows.find(({ event }) => event.id === state.eventId) || rows[0];
  state.eventId = selected?.event.id || "";
  const preview = $("preview-panel");
  preview.hidden = !selected;
  for (const button of $("day-browser").querySelectorAll("[data-order]")) {
    button.setAttribute("aria-pressed", String(button.dataset.order === state.order));
  }
  const row = (item) => programRow(item, item === selected, preview);
  if (state.order === "kind" && rows.length) {
    $("timeline").replaceChildren(...Object.entries(kinds).flatMap(([kind, label]) => {
      const track = rows.filter(({ event }) => event.kind === kind);
      if (!track.length) return [];
      const section = node("section", "", "program-track " + kind);
      section.dataset.kind = kind;
      const heading = node("h4", label);
      heading.append(node("span", String(track.length)));
      section.append(heading, ...track.map(row));
      return [section];
    }));
  } else {
    $("timeline").replaceChildren(...(rows.length ? rows.map(row) : [node("p", "선택한 날짜에 해당하는 일정이 없습니다.", "message")]));
  }
  if (selected && wideLayout.matches) renderDetails(selected.event, preview);
  else preview.replaceChildren();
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

function rangeLabel(first, last) {
  const start = utcDay(first), end = utcDay(last);
  const year = start.getUTCFullYear();
  const month = start.getUTCMonth() + 1;
  if (monthKey(first) === monthKey(last)) return year + "년 " + month + "월 " + start.getUTCDate() + "–" + end.getUTCDate() + "일";
  const endYear = end.getUTCFullYear();
  return year + "년 " + shortDay.format(start) + " – " + (year !== endYear ? endYear + "년 " : "") + shortDay.format(end);
}

function render(focusDay = "") {
  renderActiveFilters();
  for (const button of document.querySelectorAll("[data-view]")) {
    button.setAttribute("aria-pressed", String(button.dataset.view === state.view));
  }
  $("period-controls").hidden = state.view === "list";
  $("sort-control").hidden = state.view !== "list";
  $("prev").setAttribute("aria-label", state.view === "calendar" ? "이전 달" : "이전 주");
  $("next").setAttribute("aria-label", state.view === "calendar" ? "다음 달" : "다음 주");
  const [year, month] = monthKey(state.selected).split("-");

  const ready = !state.loading && !state.failed;
  $("loading").hidden = !state.loading;
  $("load-error").hidden = !state.failed;
  $("deadline-board").hidden = !ready || !$("deadline-items").children.length;
  $("date-strip").hidden = !ready || state.view !== "timeline";
  $("day-browser").hidden = !ready || state.view !== "timeline";
  $("calendar-workspace").hidden = !ready || state.view !== "calendar";
  $("list").hidden = !ready || state.view !== "list";
  $("range-hint").hidden = true;
  if (!ready) return;

  const selectedFilters = Object.fromEntries(Object.keys(fields).map((name) => [name, $(name).value]));
  const events = filterEvents(state.events, selectedFilters, state.stage, $("search").value, Date.now());
  const groups = groupByDate(events, state.stage);
  let count = events.length;
  if (state.view === "timeline") {
    const end = moveDay(state.from, 6);
    $("month").textContent = rangeLabel(state.from, end);
    count = distinctCount(groups, state.from, end);
    renderStrip(groups);
    renderTimeline(groups);
  } else if (state.view === "calendar") {
    const start = year + "-" + month + "-01";
    $("month").textContent = year + "년 " + Number(month) + "월";
    count = distinctCount(groups, start, moveDay(moveMonth(start, 1), -1));
    renderCalendar(groups);
  } else {
    $("month").textContent = "전체 기간";
    for (const option of $("sort").options) {
      const milestone = milestones.find(([field]) => field === option.value);
      option.disabled = Boolean(state.stage && milestone && milestone[2] !== state.stage);
    }
    if ($("sort").selectedOptions[0]?.disabled) $("sort").value = "next";
    renderList(events);
  }
  $("count").textContent = count + "개 대회";
  if (!count && events.length) {
    $("range-hint-text").textContent = "다른 날짜에 조건에 맞는 대회가 " + events.length + "건 있습니다.";
    $("range-hint").hidden = false;
  }
  if (focusDay) $(state.view === "calendar" ? "days" : "date-strip").querySelector('[data-day="' + focusDay + '"]')?.focus({ preventScroll: true });
  syncLocation();
}

function distinctCount(groups, from, to) {
  const ids = new Set();
  for (const [day, rows] of groups) if (day >= from && day <= to) {
    for (const id of rows.keys()) ids.add(id);
  }
  return ids.size;
}

function selectDay(day, focus = false, fromPointer = false) {
  state.selected = day;
  if (day < state.from || day > moveDay(state.from, 6)) state.from = day;
  render(focus ? day : "");
  if (fromPointer && state.view === "calendar" && matchMedia("(max-width: 760px)").matches) {
    $("agenda-title").scrollIntoView({ block: "nearest" });
  }
}

function movePeriod(offset) {
  if (state.view === "calendar") selectDay(moveMonth(state.selected, offset));
  else {
    state.from = moveDay(state.from, 7 * offset);
    selectDay(moveDay(state.selected, 7 * offset));
  }
}

function calendarKeys(event) {
  if (!event.target.dataset.day) return;
  const offsets = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
  if (!Object.hasOwn(offsets, event.key)) return;
  if (state.view === "timeline" && Math.abs(offsets[event.key]) === 7) return;
  event.preventDefault();
  selectDay(moveDay(event.target.dataset.day, offsets[event.key]), true);
}

$("date-strip").addEventListener("keydown", calendarKeys);
$("days").addEventListener("keydown", calendarKeys);
$("prev").addEventListener("click", () => movePeriod(-1));
$("next").addEventListener("click", () => movePeriod(1));
$("today").addEventListener("click", () => { state.from = state.current; selectDay(state.current); });
for (const button of document.querySelectorAll("[data-view]")) {
  button.addEventListener("click", () => { state.view = button.dataset.view; render(); });
}
for (const button of document.querySelectorAll("[data-order]")) {
  button.addEventListener("click", () => { state.order = button.dataset.order; render(); });
}
wideLayout.addEventListener("change", () => render());
for (const button of $("stage-filters").querySelectorAll("button")) {
  button.addEventListener("click", () => { state.stage = button.dataset.stage; render(); });
}
$("filter-toggle").addEventListener("click", () => {
  const hidden = !$("advanced-filters").hidden;
  $("advanced-filters").hidden = hidden;
  $("filter-toggle").setAttribute("aria-expanded", String(!hidden));
});
$("sort").addEventListener("change", () => render());
$("filters").addEventListener("submit", (event) => event.preventDefault());
$("filters").addEventListener("input", () => render());
$("reset").addEventListener("click", () => {
  $("search").value = "";
  for (const name of Object.keys(fields)) $(name).value = "";
  state.stage = "";
  render();
  $("search").focus();
});
$("detail").addEventListener("click", (event) => {
  if (event.target !== $("detail")) return;
  const { top, bottom, left, right } = $("detail").getBoundingClientRect();
  if (event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom) $("detail").close();
});
$("retry").addEventListener("click", () => loadCatalogue());
$("show-matches").addEventListener("click", () => { state.view = "list"; render(); $("list-view").focus(); });

async function loadCatalogue() {
  state.loading = true;
  state.failed = false;
  render();
  try {
    const [response, posters] = await Promise.all([
      fetch("./events.json"),
      fetch("./posters.json").then((res) => res.ok ? res.json() : {}).catch(() => ({})),
    ]);
    if (!response.ok) throw new Error("catalogue unavailable");
    const data = await response.json();
    if (!Array.isArray(data.events)) throw new Error("invalid catalogue");
    state.events = data.events;
    state.posters = posters && typeof posters === "object" ? posters : {};
    const countries = [...new Set(data.events.map((event) => event.country).filter(Boolean))]
      .sort((a, b) => countryName(a).localeCompare(countryName(b), "ko"));
    fillSelect($("country"), Object.fromEntries([...countries.map((code) => [code, countryName(code)]), ["unknown", "개최 국가 미공개"]]), params.get("country"));
    if (data.updated_at && boundary(data.updated_at) !== null) {
      $("updated").textContent = updatedFormat.format(new Date(data.updated_at)) + " 갱신";
      $("updated").title = detailDate.format(new Date(data.updated_at)) + " 갱신 · 한국 표준시";
    }
    renderDeadlines();
  } catch {
    state.failed = true;
  }
  state.loading = false;
  render();
}

await loadCatalogue();
