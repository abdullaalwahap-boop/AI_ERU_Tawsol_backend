// Standalone UI regression for the arena roster in the teacher gateway page.
//
// The roster route is staff-and-course only now, and the page has to behave when the answer is
// a refusal, when there is no token in storage but the session cookie is present, and when the
// caller switches course mid-request. jsdom runs the page's own script, so these cases exercise
// the shipped code rather than a copy of it.
//
// Run: node tests/roster_client_regression.mjs   (exit 0 = every case held)

import fs from "node:fs";
import path from "node:path";
import { JSDOM } from "jsdom";

const HTML = fs.readFileSync(
  path.join(path.dirname(new URL(import.meta.url).pathname), "..", "app", "routers", "teacher_gateway.html"),
  "utf8",
);

const LEGACY_KEY = "we_school_teacher_gateway_ledger_v3";
let failures = 0;

function check(name, ok, detail) {
  if (ok) {
    console.log(`ok   ${name}`);
  } else {
    failures += 1;
    console.log(`FAIL ${name}${detail ? ` -> ${detail}` : ""}`);
  }
}

// The page loads a course of its own on init; let that request settle before a case asserts.
const settle = () => new Promise((r) => setTimeout(r, 30));

const student = (name, totalPoints = 120) => ({
  name, uniCode: "10524311", department: "IT", totalPoints, crowns: 1, rounds: 2, accSum: 180, lastTopic: "شبكات",
});

// One page load with a scripted fetch. `roster` decides the answer per course id; an answer may
// be a list, a {status, body} refusal, or a promise the case resolves by hand.
function load({ roster, token = "t0ken", legacyLedger = null }) {
  const calls = [];
  const dom = new JSDOM(HTML, {
    runScripts: "dangerously",
    url: "https://tawsol.example/teacher-gateway",
    pretendToBeVisual: true,
    beforeParse(window) {
      // The page configures the Tailwind CDN; jsdom has no CDN, so the config call is stubbed.
      window.tailwind = { config: {} };
      if (legacyLedger) window.localStorage.setItem(LEGACY_KEY, JSON.stringify(legacyLedger));
      if (token) window.localStorage.setItem("teacher_token", token);
      window.fetch = (url, opts = {}) => {
        const target = String(url);
        calls.push({ url: target, headers: (opts && opts.headers) || {}, credentials: opts && opts.credentials });
        const m = target.match(/\/api\/v1\/games\/students\/([^/?]+)/);
        if (m) {
          const course = decodeURIComponent(m[1]);
          // A course the case does not script answers with an empty roster, so the page's own
          // init-time load cannot race a case with an undefined payload.
          const answer = course in roster ? roster[course] : [];
          const value = typeof answer === "function" ? answer(course) : answer;
          if (value && typeof value.then === "function") return value;
          if (value && value.status) {
            return Promise.resolve({
              ok: value.status >= 200 && value.status < 300,
              status: value.status,
              json: async () => value.body,
            });
          }
          return Promise.resolve({ ok: true, status: 200, json: async () => value });
        }
        // Every other endpoint the page touches answers with an empty, well-formed body.
        return Promise.resolve({ ok: true, status: 200, json: async () => [], headers: { get: () => null } });
      };
    },
  });
  return { dom, window: dom.window, calls };
}

const text = (window, id) => (window.document.getElementById(id)?.textContent || "").replace(/\s+/g, " ").trim();
const badge = (window) => text(window, "roster-active-badge");
const table = (window) => text(window, "points-tbody");

// ---------------------------------------------------------------- 1. allowed load renders
{
  const { window } = load({ roster: { NET01: [student("نور حسن")] } });
  await settle();
  await window.loadCourseStudents("NET01");
  await settle();
  check("an allowed roster renders its students", table(window).includes("نور حسن"), table(window).slice(0, 120));
  check("the count is the roster's", text(window, "kpi-students") === "1", text(window, "kpi-students"));
  check("the badge reports the loaded class", badge(window).includes("1"), badge(window));
  window.close();
}

// ------------------------------------------------- 2. a refusal clears the roster on screen
{
  const { window } = load({ roster: { NET01: [student("نور حسن")], NET02: { status: 403, body: { detail: "no" } } } });
  await settle();
  await window.loadCourseStudents("NET01");
  await settle();
  check("precondition: the first course is on screen", table(window).includes("نور حسن"), table(window).slice(0, 120));
  await window.loadCourseStudents("NET02");
  await settle();
  check("a 403 leaves no name from the previous course", !table(window).includes("نور حسن"), table(window).slice(0, 160));
  check("a 403 leaves no leader", text(window, "kpi-leader") === "—", text(window, "kpi-leader"));
  check("a 403 says the roster could not be loaded", badge(window) === "تعذر تحميل كشف المقرر", badge(window));
  window.close();
}

// ------------------------------- 3. no token in storage: the cookie carrier still reaches it
{
  const { window, calls } = load({ roster: { NET01: [student("سارة عمر")] }, token: "" });
  await settle();
  await window.loadCourseStudents("NET01");
  await settle();
  const call = calls.find((c) => c.url.includes("/games/students/NET01"));
  check("the request is made without a stored token", Boolean(call));
  check("no Authorization header is sent when storage is empty", !call || !("Authorization" in call.headers), JSON.stringify(call?.headers));
  check("the same-origin cookie carrier is requested", call?.credentials === "same-origin", String(call?.credentials));
  check("the cookie-authenticated roster renders", table(window).includes("سارة عمر"), table(window).slice(0, 120));
  window.close();
}

// ------------------------------------- 4. switching course clears before the answer arrives
{
  let release;
  const pending = new Promise((resolve) => { release = resolve; });
  const { window } = load({ roster: { NET01: [student("نور حسن")], NET03: () => pending } });
  await settle();
  await window.loadCourseStudents("NET01");
  await settle();
  check("precondition: roster present before the switch", table(window).includes("نور حسن"), table(window).slice(0, 120));
  const inFlight = window.loadCourseStudents("NET03");
  check("the previous roster is gone while the next request is in flight", !table(window).includes("نور حسن"), table(window).slice(0, 160));
  check("the badge says a load is in progress", badge(window).includes("جارٍ تحميل"), badge(window));
  release({ ok: false, status: 503, json: async () => ({ detail: "down" }) });
  await inFlight;
  await settle();
  check("a failed load leaves the roster empty", !table(window).includes("نور حسن") && text(window, "kpi-students") === "0", table(window).slice(0, 160));
  window.close();
}

// ------------------------------------------- 5. a roster left in storage does not survive load
{
  const { window } = load({ roster: {}, legacyLedger: [student("طالب من جلسة سابقة", 900)] });
  await settle();
  check("the legacy storage key is deleted on load", window.localStorage.getItem(LEGACY_KEY) === null);
  check("names from the old storage key never render", !table(window).includes("طالب من جلسة سابقة"), table(window).slice(0, 160));
  window.close();
}

// ------------------------- 6. the page asks for no school-wide board and posts no result
{
  const { window, calls } = load({ roster: { NET01: [student("نور حسن")] } });
  await settle();
  await window.loadCourseStudents("NET01");
  await settle();
  const urls = calls.map((c) => c.url).join(" ");
  check("the page does not fetch the school-wide board", !urls.includes("/games/ledger"), urls.slice(0, 160));
  check("the page does not post a game result", !urls.includes("/games/attempts"), urls.slice(0, 160));
  check("the points table shows the course roster only", table(window).includes("نور حسن"), table(window).slice(0, 120));
  window.close();
}

// ------------------------- 7. an empty course is playable and says so, with nothing stored
{
  const { window } = load({ roster: { NET01: [] } });
  await settle();
  await window.loadCourseStudents("NET01");
  await settle();
  check("an empty course says nobody is enrolled", badge(window).includes("لا يوجد طلاب مسجلون"), badge(window));
  check("an empty course renders an empty table", text(window, "kpi-students") === "0", text(window, "kpi-students"));
  check("an empty course is not an error", !badge(window).includes("تعذر"), badge(window));
  window.close();
}

// ------------------------- 8. a loaded roster is not written to storage anywhere
{
  const { window } = load({ roster: { NET01: [student("نور حسن")] } });
  await settle();
  await window.loadCourseStudents("NET01");
  await settle();
  const stored = [];
  for (let i = 0; i < window.localStorage.length; i += 1) {
    const key = window.localStorage.key(i);
    stored.push(`${key}=${window.localStorage.getItem(key)}`);
  }
  const blob = stored.join("\n");
  check("no storage key holds a student name", !blob.includes("نور حسن"), blob.slice(0, 160));
  check("the legacy roster key stays deleted", window.localStorage.getItem(LEGACY_KEY) === null);
  window.close();
}

// ------------------------- 9. a round completes on an empty course, and says it is not saved
{
  const { window, calls } = load({ roster: { NET01: [] } });
  await settle();
  await window.loadCourseStudents("NET01");
  await settle();
  // `state` is a const in the page's script, so it is read through the page's own scope.
  check("precondition: nothing is selected on an empty course",
        window.eval("state.selectedStudent === null"), String(window.eval("String(state.selectedStudent)")));

  // The teacher types the name in the picker's manual field, exactly as the page reads it.
  window.document.getElementById("input-custom-name").value = "طالب تجريبي";
  const typed = window.eval('($("input-custom-name").value || "").trim() || $("sel-student-roster").value || "طالب WE"');
  check("the typed name is the one the page would use", typed === "طالب تجريبي", typed);

  window.eval(`launchArena(CURRICULUM_PACKS.osi_layers, "speed_challenge", ${JSON.stringify(typed)})`);
  window.eval("state.score = 320; state.correct = 4; state.maxStreak = 2; 1");
  window.eval("finishGame()");
  await settle();

  const summary = window.document.getElementById("stage-summary");
  check("the summary is visible after the round", !summary.classList.contains("hidden"));
  check("a score renders", text(window, "sum-score") === "320", text(window, "sum-score"));
  check("the note says the result is not saved to the school record",
        text(window, "sum-saved-note").includes("لم تُحفظ") && text(window, "sum-saved-note").includes("سجل المدرسة"),
        text(window, "sum-saved-note").slice(0, 120));
  check("the round posts nothing", !calls.map((c) => c.url).join(" ").includes("/games/attempts"));
  window.close();
}

console.log(failures === 0 ? "\nall cases held" : `\n${failures} case(s) failed`);
process.exit(failures === 0 ? 0 : 1);
