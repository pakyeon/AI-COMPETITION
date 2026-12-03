const $ = (id) => document.getElementById(id);
const zone = "Asia/Seoul";
const dates = [
  ["application_deadline", "접수 마감", "application"],
  ["submission_deadline", "제출 마감", "submission"],
  ["event_start", "행사 시작", "event"],
  ["event_end", "행사 종료", "event"],
];
const kinds = { hackathon: "해커톤", competition: "경진대회", challenge: "챌린지" };
const modes = { online: "온라인", onsite: "오프라인", hybrid: "하이브리드", unknown: "미공개" };
const scales = { large: "대규모", medium: "중규모", small: "소규모", unknown: "미공개" };
const statuses = { scheduled: "예정", upcoming: "접수 예정", open: "접수 중", ended: "종료", cancelled: "취소" };
const countryNames = new Intl.DisplayNames("ko", { type: "region" });
const ymd = new Intl.DateTimeFormat("en-CA", { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit" });
const timeFormat = new Intl.DateTimeFormat("ko-KR", { timeZone: zone, dateStyle: "medium", timeStyle: "short" });
const dayFormat = new Intl.DateTimeFormat("ko-KR", { timeZone: "UTC", month: "long", day: "numeric", weekday: "long" });
const key = (value) => value.length === 10 ? value : ymd.format(new Date(value));
const utcKey = (value) => value.toISOString().slice(0, 10);
const dateOnly = (value) => new Date(value + "T00:00:00Z");
const monthOf = (value) => value.slice(0, 7);
const formatDate = (value) => value.length === 10 ? value : timeFormat.format(new Date(value));
const country = (code) => code ? countryNames.of(code) : "미공개";
const filterFields = ["country", "kind", "mode", "scale"];
const state = { events: [], current: key(new Date().toISOString()), view: "calendar" };
state.selected = state.current;
state.month = monthOf(state.current);

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function safeLink(url, label) {
  try {
    if (new URL(url).protocol !== "https:") return null;
    const anchor = node("a", label);
    anchor.href = url;
    anchor.target = "_blank";
    anchor.rel = "noopener noreferrer";
    return anchor;
  } catch {
    return null;
  }
}

function filtered() {
  const query = $("search").value.trim().toLocaleLowerCase("ko");
  return state.events.filter((event) => {
    const text = [event.title, event.organizer, event.location, country(event.country), event.source].join(" ").toLocaleLowerCase("ko");
    return text.includes(query) && filterFields.every((field) => {
      const value = $(field).value;
      if (field === "country" && value === "eligible-kr") return event.korea_eligible === true;
      return !value || (event[field] || "unknown") === value;
    });
  });
}

function timings(events) {
  return events.flatMap((event) => {
    const items = [];
    for (const [field, label, category] of dates) {
      const value = event[field];
      if (!value) continue;
      const day = key(value);
      if (field === "event_end" && event.event_start && day === key(event.event_start)) continue;
      items.push({ day, label, category, value, event });
    }
    return items;
  }).sort((a, b) => a.day.localeCompare(b.day) || a.event.title.localeCompare(b.event.title));
}

function showDetails(event) {
  $("detail-type").textContent = [kinds[event.kind], modes[event.mode], statuses[event.status]].filter(Boolean).join(" · ");
  $("detail-title").textContent = event.title;
  const fields = [
    ...dates.map(([field, label]) => [label, event[field] && formatDate(event[field])]),
    ["주최사", event.organizer], ["개최 국가", country(event.country)], ["장소", event.location],
    ["참가 가능 지역", event.eligible_regions || (event.korea_eligible ? "한국 대상" : "")],
    ["참가 자격", event.eligibility], ["대회 규모", scales[event.scale]], ["공개 상금", event.prize],
    ["공개 참가 등록 수", event.participants > 0 ? event.participants.toLocaleString("ko-KR") : ""],
    ["마지막 확인", event.last_verified],
  ];
  $("detail-fields").replaceChildren(...fields.filter(([, value]) => value).flatMap(([label, value]) => [node("dt", label), node("dd", value)]));
  $("detail-links").replaceChildren(...[
    safeLink(event.official_url, "공식 공고"),
    event.discovery_url && event.discovery_url !== event.official_url ? safeLink(event.discovery_url, "발견 출처") : null,
  ].filter(Boolean));
  $("detail").showModal();
}

function eventButton(event, className, label = "") {
  const button = node("button", label, className);
  button.type = "button";
  button.addEventListener("click", () => showDetails(event));
  return button;
}

function renderAgenda(entries) {
  const matching = entries.filter((item) => item.day === state.selected);
  $("agenda-date").textContent = dayFormat.format(dateOnly(state.selected));
  const card = (item, includeDate = false) => {
    const button = eventButton(item.event, "agenda-card");
    button.append(
      node("span", (includeDate ? item.day.slice(5).replace("-", "/") + " · " : "") + item.label, "tag " + item.category),
      node("strong", item.event.title),
      node("small", [item.event.status === "cancelled" ? "취소" : "", item.event.source, modes[item.event.mode]].filter(Boolean).join(" · ")),
    );
    return button;
  };
  $("agenda-items").replaceChildren(...(matching.length ? matching.map((item) => card(item)) : [node("p", "선택한 날짜에 일정이 없습니다.", "message")]));
  const upcoming = entries.filter((item) => item.day > state.selected && item.event.status !== "cancelled").slice(0, 4);
  $("upcoming").hidden = matching.length > 0 || !upcoming.length;
  $("upcoming-items").replaceChildren(...upcoming.map((item) => card(item, true)));
}

function selectDay(day) {
  state.selected = day;
  state.month = monthOf(day);
  render(day);
  if (window.matchMedia("(max-width: 760px)").matches) {
    $("agenda-title").scrollIntoView({ block: "nearest" });
  }
}

function renderCalendar(entries, focusDay) {
  const atDate = new Map();
  for (const item of entries) {
    if (!atDate.has(item.day)) atDate.set(item.day, []);
    atDate.get(item.day).push(item);
  }
  const monthStart = dateOnly(state.month + "-01");
  const nextMonth = shiftedMonth(1);
  const last = dateOnly(nextMonth + "-01");
  const count = Math.ceil((monthStart.getUTCDay() + Math.round((last - monthStart) / 86400000)) / 7) * 7;
  const cells = [];
  let focusTarget = null;
  for (let index = 0; index < count; index++) {
    const current = new Date(monthStart);
    current.setUTCDate(1 + index - monthStart.getUTCDay());
    const day = utcKey(current);
    const items = atDate.get(day) || [];
    const outside = monthOf(day) !== state.month;
    const cell = node("div", "", "day" + (outside ? " outside" : "") + (day === state.selected ? " selected" : ""));
    const button = node("button", String(current.getUTCDate()), "day-button");
    button.type = "button";
    button.setAttribute("aria-label", dayFormat.format(current) + (items.length ? " 일정 " + items.length + "건" : ""));
    button.setAttribute("aria-pressed", String(day === state.selected));
    if (day === state.current) button.setAttribute("aria-current", "date");
    button.addEventListener("click", () => selectDay(day));
    cell.append(button);
    if (day === focusDay) focusTarget = button;
    for (const item of items.slice(0, 2)) {
      const chip = eventButton(item.event, "chip " + item.category, item.event.title);
      chip.title = item.label + " · " + item.event.title;
      chip.setAttribute("aria-label", chip.title);
      if (window.matchMedia("(max-width: 520px)").matches) chip.tabIndex = -1;
      cell.append(chip);
    }
    if (items.length > 2) {
      const more = node("button", "+" + (items.length - 2), "more");
      more.type = "button";
      more.setAttribute("aria-label", items.length + "개 일정 모두 보기");
      more.addEventListener("click", () => selectDay(day));
      cell.append(more);
    }
    cells.push(cell);
  }
  $("days").replaceChildren(...cells);
  focusTarget?.focus({ preventScroll: true });
}

function sortValue(event, rule) {
  if (rule === "name") return event.title;
  if (rule === "event") return event.event_start ? key(event.event_start) : "9999-99-99";
  const all = [event.application_deadline, event.submission_deadline].filter(Boolean).map(key).sort();
  return all.find((day) => day >= state.current) || all.at(-1) || "9999-99-99";
}

function renderList(events) {
  const rule = $("sort").value;
  const rows = [...events].sort((a, b) => sortValue(a, rule).localeCompare(sortValue(b, rule), "ko") || a.title.localeCompare(b.title, "ko"));
  $("list").replaceChildren(...(rows.length ? rows.map((event) => {
    const row = eventButton(event, "list-row");
    const text = node("span");
    text.append(node("strong", event.title), node("small", [event.source, kinds[event.kind], modes[event.mode], statuses[event.status]].filter(Boolean).join(" · ")));
    const day = rule === "name" ? sortValue(event, "deadline") : sortValue(event, rule);
    row.append(text);
    if (day !== "9999-99-99") {
      const time = node("time", day);
      time.dateTime = day;
      row.append(time);
    }
    return row;
  }) : [node("p", "선택한 조건에 맞는 대회가 없습니다.", "message")]));
}

function render(focusDay) {
  const events = filtered();
  const entries = timings(events);
  const [year, month] = state.month.split("-");
  $("month").textContent = year + "년 " + Number(month) + "월";
  $("month").hidden = state.view === "list";
  $("prev").hidden = state.view === "list";
  $("next").hidden = state.view === "list";
  $("today").hidden = state.view === "list";
  $("calendar").hidden = state.view !== "calendar";
  $("list").hidden = state.view !== "list";
  $("sort-control").hidden = state.view !== "list";
  $("calendar-view").setAttribute("aria-pressed", String(state.view === "calendar"));
  $("list-view").setAttribute("aria-pressed", String(state.view === "list"));
  const monthEvents = new Set(entries.filter((item) => monthOf(item.day) === state.month).map((item) => item.event.id));
  $("count").textContent = (state.view === "calendar" ? monthEvents.size : events.length) + "개 대회";
  if (state.view === "calendar") renderCalendar(entries, focusDay);
  else renderList(events);
  renderAgenda(entries);
}

function shiftedMonth(offset) {
  const [year, month] = state.month.split("-").map(Number);
  return utcKey(new Date(Date.UTC(year, month - 1 + offset, 1))).slice(0, 7);
}

function move(offset) {
  state.month = shiftedMonth(offset);
  state.selected = state.month + "-01";
  render();
}

$("prev").addEventListener("click", () => move(-1));
$("next").addEventListener("click", () => move(1));
$("today").addEventListener("click", () => selectDay(state.current));
$("calendar-view").addEventListener("click", () => { state.view = "calendar"; render(); });
$("list-view").addEventListener("click", () => { state.view = "list"; render(); });
$("sort").addEventListener("change", () => render());
$("filters").addEventListener("submit", (event) => event.preventDefault());
$("filters").addEventListener("input", () => render());
$("filters").addEventListener("reset", () => setTimeout(() => render(), 0));

render();
try {
  const response = await fetch("./events.json");
  if (!response.ok) throw new Error("catalogue unavailable");
  const data = await response.json();
  state.events = data.events;
  const codes = [...new Set(state.events.map((event) => event.country || "unknown"))];
  codes.sort((a, b) => country(a === "unknown" ? "" : a).localeCompare(country(b === "unknown" ? "" : b), "ko"));
  if (state.events.some((event) => event.korea_eligible === true)) {
    const eligibility = node("option", "한국 대상 (참가 자격)");
    eligibility.value = "eligible-kr";
    $("country").append(eligibility);
  }
  for (const code of codes) {
    const option = node("option", code === "KR" ? "대한민국 개최" : country(code === "unknown" ? "" : code));
    option.value = code;
    $("country").append(option);
  }
  if (data.updated_at) $("updated").textContent = "갱신 " + timeFormat.format(new Date(data.updated_at));
  render();
} catch {
  $("load-error").hidden = false;
}
