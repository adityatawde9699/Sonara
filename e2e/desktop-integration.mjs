// Desktop-integration test of the real app through WebDriver.
//
// Covers what the smoke test does not:
//   1. a document passed on the command line opens on launch;
//   2. speech prepared from it drives the OS media session (MediaSession
//      metadata; on Linux, an MPRIS player when the WebView provides one);
//   3. the window's size survives a restart, and closing the window stops
//      every worker Sonara started;
//   4. the next launch restores the session paused;
//   5. "Open With" while Sonara runs: a second launch with a file hands it to
//      the running instance and exits;
//   6. a crash while speech is being prepared: no worker outlives Sonara, and
//      the next launch offers the document again, reusing finished passages
//      and resuming paused where the listener was.
//
// Usage (Linux, after `npm run build` in ui-react and `cargo build` in
// src-tauri; needs tauri-driver, WebKitWebDriver, a Piper voice, a D-Bus
// session bus and a display):
//   dbus-run-session -- xvfb-run -a node e2e/desktop-integration.mjs [path/to/sonara-desktop]
// No other Sonara may be running on the same session bus: the second launch
// would hand its file to that one instead.

import { execFileSync, spawn } from "node:child_process";
import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const ROOT = resolve(import.meta.dirname, "..");
const APPLICATION = resolve(process.argv[2] ?? join(ROOT, "src-tauri/target/debug/sonara-desktop"));
const DRIVER_PORT = 4446;
const DRIVER = `http://127.0.0.1:${DRIVER_PORT}`;
const STEP_TIMEOUT_MS = 30_000;
const SYNTHESIS_TIMEOUT_MS = 240_000;

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

async function webdriver(method, path, body) {
  const response = await fetch(`${DRIVER}${path}`, {
    method,
    headers: { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const payload = await response.json();
  if (!response.ok) throw new Error(`${method} ${path}: ${payload.value?.message ?? response.status}`);
  return payload.value;
}

async function waitFor(description, check, timeoutMs = STEP_TIMEOUT_MS) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    try {
      last = await check();
      if (last) return last;
    } catch (error) {
      last = error;
    }
    await sleep(250);
  }
  throw new Error(`Timed out waiting for ${description} (last: ${last instanceof Error ? last.message : JSON.stringify(last)})`);
}

/** Process ids of `pid`'s descendants. */
function descendants(pid) {
  let out = "";
  try {
    out = execFileSync("ps", ["-e", "-o", "pid=,ppid="], { encoding: "utf8" });
  } catch {
    return [];
  }
  const children = new Map();
  for (const line of out.trim().split("\n")) {
    const [child, parent] = line.trim().split(/\s+/).map(Number);
    if (!children.has(parent)) children.set(parent, []);
    children.get(parent).push(child);
  }
  const found = [];
  const queue = [pid];
  while (queue.length) {
    for (const child of children.get(queue.shift()) ?? []) {
      found.push(child);
      queue.push(child);
    }
  }
  return found;
}

const alive = (pid) => {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
};

/** The newest Sonara process started from APPLICATION. */
function appPid() {
  const out = execFileSync("pgrep", ["-n", "-x", "sonara-desktop"], { encoding: "utf8" }).trim();
  return Number(out);
}

/** MPRIS players owned by `pid` on the session bus, if busctl is available. */
function mprisPlayers(pid) {
  const owners = new Set([pid, ...descendants(pid)].map(String));
  try {
    const out = execFileSync("busctl", ["--user", "list", "--no-pager"], { encoding: "utf8" });
    return out.split("\n").filter((line) => line.startsWith("org.mpris.MediaPlayer2.") && owners.has(line.split(/\s+/)[1])).map((line) => line.split(/\s+/)[0]);
  } catch {
    return null;
  }
}

async function main() {
  const work = mkdtempSync(join(tmpdir(), "sonara-desktop-e2e-"));
  const dataHome = join(work, "data");
  mkdirSync(dataHome);
  const first = join(work, "launch-notes.md");
  writeFileSync(first, "# Launch notes\n\nSonara opened this file from its command line.\n\nIt prepared the speech on this device.\n");
  const long = join(work, "long notes.txt");
  writeFileSync(long, Array.from({ length: 40 }, (_, i) => `Paragraph ${i + 1} talks about something for a little while, so that synthesis takes some time.`).join("\n\n") + "\n");
  const second = join(work, "handed over.txt");
  writeFileSync(second, "A second launch handed this file to the running Sonara.\n");
  const env = { ...process.env, XDG_DATA_HOME: dataHome };
  const driver = spawn("tauri-driver", ["--port", String(DRIVER_PORT), "--native-port", String(DRIVER_PORT + 1)], { env, stdio: ["ignore", "inherit", "inherit"] });
  const step = (name) => console.log(`• ${name}`);
  let session;
  const launch = async (args = []) => {
    session = (await webdriver("POST", "/session", {
      capabilities: { alwaysMatch: { "tauri:options": { application: APPLICATION, args } } },
    })).sessionId;
  };
  const run = (script, args = []) => webdriver("POST", `/session/${session}/execute/sync`, { script, args });
  const runAsync = (script, args = []) => webdriver("POST", `/session/${session}/execute/async`, { script, args });
  const bodyText = () => run("return document.body.innerText");
  const click = async (selector) => {
    const element = await waitFor(`element ${selector}`, () =>
      webdriver("POST", `/session/${session}/element`, { using: "css selector", value: selector }));
    await webdriver("POST", `/session/${session}/element/${Object.values(element)[0]}/click`, {});
  };
  try {
    await waitFor("tauri-driver", async () => (await fetch(`${DRIVER}/status`)).ok);

    step("launching Sonara with a document on the command line");
    await launch([first]);
    await waitFor("the document from the command line", async () => {
      const card = await run(`return [document.querySelector("#document-title")?.textContent ?? "", document.querySelector("#document-detail")?.textContent ?? ""]`);
      if (card[0] === "launch-notes.md" && card[1].startsWith("Opened on this device")) return card;
      throw new Error(JSON.stringify(card));
    });

    step("preparing speech for it");
    await click("#start-synthesis");
    await waitFor("synthesis to finish", async () => {
      const text = await bodyText();
      if (/Speech generation failed|is not installed/i.test(text)) throw new Error(text.slice(0, 400));
      return /Ready to listen · \d+ passages/.test(text);
    }, SYNTHESIS_TIMEOUT_MS);

    step("publishing the session to the OS media controls");
    const media = await waitFor("media session metadata", () => run(`
      const session = navigator.mediaSession;
      if (!session) return { supported: false };
      return session.metadata ? { supported: true, title: session.metadata.title, album: session.metadata.album, state: session.playbackState } : null;
    `));
    if (media.supported) {
      if (media.title !== "launch-notes.md" || !/^Passage 1 of \d+$/.test(media.album) || media.state !== "paused") {
        throw new Error(`unexpected media session ${JSON.stringify(media)}`);
      }
      console.log(`  MediaSession: ${media.title} · ${media.album} · ${media.state}`);
    } else {
      console.log("  this WebView has no MediaSession API");
    }

    step("playing, and moving to the next passage as a tray click would");
    await click("button[aria-label='Play audio narration']");
    await waitFor("playback", async () => (await run("return !document.querySelector('audio')?.paused")));
    const pid = appPid();
    if (media.supported) {
      const players = await waitFor("an MPRIS player", async () => mprisPlayers(pid)?.length ? mprisPlayers(pid) : null, 5_000).catch(() => null);
      console.log(players ? `  MPRIS: ${players.join(", ")}` : "  MPRIS: none (this WebKitGTK does not export media sessions over D-Bus)");
      await waitFor("the media session to say playing", async () => (await run("return navigator.mediaSession.playbackState")) === "playing");
    }
    // The same event the tray and global shortcuts emit.
    await run("document.querySelector('audio').pause(); return true");
    const before = Number((await run("return document.querySelector('audio').getAttribute('src')")).split("/").pop());
    await runAsync(`const done = arguments[arguments.length - 1];
      window.__TAURI__.event.emit("desktop-action", "next-passage").then(() => done(true));`);
    await waitFor("passage 2", async () => {
      const src = await run("return document.querySelector('audio')?.getAttribute('src') ?? ''");
      if (src.endsWith(`/${before + 1}`)) return true;
      throw new Error(src);
    });

    step("resizing the window, then ending Sonara as a logout would (SIGTERM)");
    await webdriver("POST", `/session/${session}/window/rect`, { width: 1040, height: 640 });
    const size = await waitFor("the new size", async () => {
      const inner = await run("return [window.innerWidth, window.innerHeight]");
      return inner[0] !== 980 ? inner : null;
    });
    console.log(`  content ${size[0]}×${size[1]}`);
    const workers = descendants(pid);
    if (!workers.length) throw new Error("expected a speech or audio worker under Sonara");
    process.kill(pid, "SIGTERM");
    await waitFor("Sonara to exit", async () => !alive(pid), 15_000);
    const survivors = await waitFor("its workers to stop", async () => {
      const left = workers.filter(alive);
      return left.length ? null : true;
    }, 15_000).catch(() => workers.filter(alive));
    if (survivors !== true) throw new Error(`workers outlived the app: ${survivors.join(", ")}`);
    await webdriver("DELETE", `/session/${session}`).catch(() => undefined);
    console.log(`  ${workers.length} child process(es) stopped with the window`);
    // Written by the exit path, so its presence shows the exit was clean.
    const saved = JSON.parse(readFileSync(join(dataHome, "com.sonara.reader", "window-state.json"), "utf8"));
    console.log(`  saved window ${saved.width}×${saved.height}${saved.maximized ? " (maximized)" : ""}`);

    step("relaunching: same size, session restored and paused");
    await launch();
    await waitFor("the restored session", async () => (await bodyText()).includes("Continue listening"));
    const restored = await run("return [window.innerWidth, window.innerHeight]");
    if (Math.abs(restored[0] - size[0]) > 1 || Math.abs(restored[1] - size[1]) > 1) {
      throw new Error(`window size not restored: ${restored} after ${size}`);
    }
    if (!(await run("return document.querySelector('audio')?.paused ?? true"))) throw new Error("playback resumed on its own");
    console.log(`  content ${restored[0]}×${restored[1]}, paused`);

    step("Open With while Sonara runs: a second launch hands the file over");
    const handover = spawn(APPLICATION, [second], { env, stdio: "ignore" });
    const code = await new Promise((done) => handover.on("exit", done));
    if (code !== 0) throw new Error(`the second launch exited with ${code}`);
    await waitFor("the handed-over document", async () => {
      const card = await run(`return [document.querySelector("#document-title")?.textContent ?? "", document.querySelector("#document-detail")?.textContent ?? ""]`);
      if (card[0] === "handed over.txt" && card[1].includes("ready to prepare speech")) return true;
      throw new Error(JSON.stringify(card));
    });
    console.log("  the second launch exited and the running window opened the file");

    step("a crash while preparing speech, then the next launch");
    await webdriver("DELETE", `/session/${session}`).catch(() => undefined);
    session = undefined;
    await waitFor("the previous Sonara to exit", async () => {
      try { appPid(); return null; } catch { return true; }
    }, 15_000);
    await launch([long]);
    await click("#start-synthesis");
    const ready = (count) => async () => {
      const match = (await bodyText()).match(/(\d+) of \d+ passages ready/);
      return match && Number(match[1]) >= count ? match[0] : null;
    };
    await waitFor("the first passages", ready(3), SYNTHESIS_TIMEOUT_MS);
    await click("button[aria-label='Play audio narration']");
    await waitFor("playback", async () => (await run("return !document.querySelector('audio')?.paused")));
    await sleep(1200);
    await click("button[aria-label='Pause audio narration']");
    const listenedTo = await run("return document.querySelector('audio').currentTime");
    await sleep(1200); // progress is saved within a second
    const crashed = appPid();
    const crashedWorkers = descendants(crashed);
    process.kill(crashed, "SIGKILL");
    await waitFor("the crashed Sonara to go", async () => !alive(crashed), 15_000);
    const orphans = await waitFor("its workers to stop", async () => (crashedWorkers.some(alive) ? null : true), 15_000)
      .catch(() => crashedWorkers.filter(alive));
    if (orphans !== true) throw new Error(`workers outlived a crash: ${orphans.join(", ")}`);
    await webdriver("DELETE", `/session/${session}`).catch(() => undefined);
    await launch();
    await waitFor("the interrupted document", async () => {
      const card = await run(`return [document.querySelector("#document-title")?.textContent ?? "", document.querySelector("#document-detail")?.textContent ?? ""]`);
      if (card[0] === "long notes.txt" && /closed before this document's speech was ready/.test(card[1])) return true;
      throw new Error(JSON.stringify(card));
    });
    await click("#start-synthesis");
    await waitFor("the restored position", async () => {
      const audio = await run("return [document.querySelector('audio')?.getAttribute('src') ?? '', document.querySelector('audio')?.currentTime ?? 0]");
      if (audio[0].endsWith("/0") && Math.abs(audio[1] - listenedTo) < 1.5) return true;
      throw new Error(JSON.stringify(audio));
    }, SYNTHESIS_TIMEOUT_MS);
    if (!(await run("return document.querySelector('audio').paused"))) throw new Error("playback resumed on its own after a crash");
    console.log(`  ${crashedWorkers.length} child process(es) stopped with the crash; reopened at ${listenedTo.toFixed(1)} s, paused`);

    console.log("Desktop integration test passed.");
  } finally {
    if (session) await webdriver("DELETE", `/session/${session}`).catch(() => undefined);
    driver.kill();
    rmSync(work, { recursive: true, force: true });
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
