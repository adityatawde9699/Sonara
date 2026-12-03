// End-to-end smoke test of the real desktop app through WebDriver.
//
// Starts `tauri-driver` (which drives WebKitWebDriver on Linux), launches a
// debug build of Sonara against an isolated data directory, and checks the
// whole path that unit tests cannot: a document reopened from the backend
// library, real Piper synthesis by the Python worker, the session reaching
// the player, passage audio loading from the loopback audio server, and the
// reading view highlighting the passage being spoken.
//
// The native file picker cannot be automated, so the test seeds the library
// with a document instead; reopening by hash goes through the same backend
// validation the picker uses.
//
// Usage (Linux, after `npm run build` in ui-react and `cargo build` in
// src-tauri; needs tauri-driver, WebKitWebDriver, a Piper voice and Xvfb or
// a display):
//   xvfb-run -a node e2e/desktop-smoke.mjs [path/to/sonara-desktop]
// No npm dependencies: it speaks the W3C WebDriver protocol with fetch.
//
// With SONARA_E2E_ENGINE=kokoro it reads with Kokoro (voice af_sarah, or
// SONARA_E2E_KOKORO_VOICE) instead of Piper; Kokoro must be installed in the
// checkout (models/kokoro and .cache/kokoro-venv, or SONARA_KOKORO_PYTHON).
//
// With SONARA_E2E_LLAMA_GGUF set to a GGUF model, it also starts
// `llama-server` from PATH and asks the assistant about the document,
// checking the answer streams into the drawer before it is complete.

import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, mkdirSync, readdirSync, rmSync, writeFileSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const ROOT = resolve(import.meta.dirname, "..");
const APPLICATION = resolve(process.argv[2] ?? join(ROOT, "src-tauri/target/debug/sonara-desktop"));
const DRIVER_PORT = 4444;
const DRIVER = `http://127.0.0.1:${DRIVER_PORT}`;
const IDENTIFIER = JSON.parse(readFileSync(join(ROOT, "src-tauri/tauri.conf.json"), "utf8")).identifier;
const STEP_TIMEOUT_MS = 30_000;
const SYNTHESIS_TIMEOUT_MS = 240_000;
const LLAMA_PORT = 18432;
const ENGINE = process.env.SONARA_E2E_ENGINE ?? "piper";
if (!["piper", "kokoro"].includes(ENGINE)) throw new Error("SONARA_E2E_ENGINE must be piper or kokoro");
const KOKORO_VOICE = process.env.SONARA_E2E_KOKORO_VOICE ?? "af_sarah";

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

async function webdriver(method, path, body) {
  const response = await fetch(`${DRIVER}${path}`, {
    method,
    headers: { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(`${method} ${path}: ${payload.value?.message ?? response.status}`);
  }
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

/** Seed Sonara 1.x data: a version 1 library and a 1.x audio cache. */
function seedLibrary(dataHome) {
  const documents = join(dataHome, "documents");
  mkdirSync(documents, { recursive: true });
  const documentPath = join(documents, "smoke-notes.txt");
  // Enough passages that playback can be seen starting before synthesis ends.
  const filler = Array.from({ length: 24 }, (_, index) =>
    `Paragraph ${index + 3} gives the speech worker more to prepare while the first passage plays.`);
  const text = ["Sonara end-to-end check.", "The library reopened this file, and Piper read it aloud on this device.", ...filler]
    .join("\n\n") + "\n";
  writeFileSync(documentPath, text);
  const appData = join(dataHome, IDENTIFIER);
  mkdirSync(appData, { recursive: true });
  writeFileSync(join(appData, "library.json"), JSON.stringify({
    version: 1,
    entries: [{
      sourceSha256: createHash("sha256").update(text).digest("hex"),
      sourceName: "smoke-notes.txt",
      sourcePath: documentPath,
      voice: "en_US-ryan-medium",
      engine: "Piper",
      chunksCount: 2,
      totalDurationSeconds: 6,
      lastListenedAt: Date.now(),
    }],
  }));
  // A 1.x cache, which the version 2 migration moves to audio-cache/.
  const legacyCache = join(appData, "reader-output", ".sonara-audio-cache");
  mkdirSync(legacyCache, { recursive: true });
  writeFileSync(join(legacyCache, "seeded.wav"), "cached");
  return appData;
}

/** The version 2 layout the app should leave behind after one finished run. */
function checkDataLayout(appData) {
  const expect = (condition, message) => {
    if (!condition) throw new Error(`data layout: ${message}`);
  };
  expect(readFileSync(join(appData, "data-version"), "utf8").trim() === "2", "data-version is not 2");
  expect(JSON.parse(readFileSync(join(appData, "library.json"), "utf8")).version === 2, "library.json is not version 2");
  expect(existsSync(join(appData, "library.json.v1.bak")), "the version 1 library was not backed up");
  expect(!existsSync(join(appData, "reader-output")), "reader-output/ was not removed");
  expect(existsSync(join(appData, "audio-cache", "seeded.wav")), "the 1.x cache was not moved");
  const runs = readdirSync(join(appData, "sessions"));
  expect(runs.length === 1, `expected one session run, found ${runs.length}`);
  const run = join(appData, "sessions", runs[0]);
  expect(readFileSync(join(appData, "current-session"), "utf8").trim() === runs[0], "current-session does not name the run");
  const recorded = JSON.parse(readFileSync(join(run, "session.json"), "utf8"));
  expect(recorded.version === 2, "session.json is not version 2");
  // The run used the engine asked for, not a fallback: the session says so,
  // and the audio has that engine's sample rate (Kokoro 24 kHz; the Piper
  // voices used here 22.05 kHz).
  const engine = ENGINE === "kokoro" ? "Kokoro" : "Piper";
  expect(recorded.engine === engine, `session.json names engine ${recorded.engine}, not ${engine}`);
  if (ENGINE === "kokoro") expect(recorded.voice === KOKORO_VOICE, `session.json names voice ${recorded.voice}`);
  const wavs = readdirSync(join(run, "chunks"), { recursive: true }).filter((name) => String(name).endsWith(".wav"));
  expect(wavs.length > 0, "the run has no audio files");
  const rate = readFileSync(join(run, "chunks", String(wavs[0]))).readUInt32LE(24);
  expect(rate === (ENGINE === "kokoro" ? 24000 : 22050), `audio is ${rate} Hz`);
  expect(!existsSync(join(run, "speech.wav")), "the desktop run wrote a combined speech.wav");
}

async function main() {
  const dataHome = mkdtempSync(join(tmpdir(), "sonara-e2e-"));
  const appData = seedLibrary(dataHome);
  // The app inherits this environment through tauri-driver and
  // WebKitWebDriver, so its app-local data lands in the temporary directory.
  const driver = spawn("tauri-driver", ["--port", String(DRIVER_PORT)], {
    env: { ...process.env, XDG_DATA_HOME: dataHome },
    stdio: ["ignore", "inherit", "inherit"],
  });
  let session;
  let llama;
  const step = (name) => console.log(`• ${name}`);
  try {
    await waitFor("tauri-driver", async () => (await fetch(`${DRIVER}/status`)).ok);
    step("launching Sonara");
    session = (await webdriver("POST", "/session", {
      capabilities: { alwaysMatch: { "tauri:options": { application: APPLICATION } } },
    })).sessionId;
    const run = (script, args = []) => webdriver("POST", `/session/${session}/execute/sync`, { script, args });
    const click = async (selector) => {
      const element = await waitFor(`element ${selector}`, () =>
        webdriver("POST", `/session/${session}/element`, { using: "css selector", value: selector }));
      await webdriver("POST", `/session/${session}/element/${Object.values(element)[0]}/click`, {});
    };
    const bodyText = () => run("return document.body.innerText");

    await waitFor("the main window", async () => (await bodyText()).includes("Listen to your documents"));
    if (ENGINE === "kokoro") {
      step(`choosing Kokoro (${KOKORO_VOICE})`);
      // The settings Settings → Speech engine writes; read when the app starts.
      await run(`localStorage.setItem("sonara_speech_engine", "kokoro");
        localStorage.setItem("sonara_selected_voice", arguments[0]);
        location.reload(); return true;`, [KOKORO_VOICE]);
      await waitFor("the main window after reloading", async () => (await bodyText()).includes("Listen to your documents"));
    }

    step("opening the library seeded by the backend");
    await click("button[title='Library']");
    await waitFor("the library row", async () => (await bodyText()).includes("smoke-notes.txt"));

    step("reopening the document by hash");
    await click("button[aria-label='Listen again: smoke-notes.txt']");
    await waitFor("the document to be selected", async () =>
      (await bodyText()).includes("Selected from your library"));

    step(`preparing speech with the local Python worker and ${ENGINE === "kokoro" ? "Kokoro" : "Piper"}`);
    await click("#start-synthesis");
    // Streaming: the player appears, pointing at passage 1, while later
    // passages are still being synthesized.
    let streamed = null;
    const ready = await waitFor("synthesis to finish", async () => {
      const page = await run(`return {
        text: document.body.innerText,
        src: document.querySelector("audio")?.getAttribute("src") ?? "",
      }`);
      if (/Speech generation failed|could not|is not installed/i.test(page.text) && !page.text.includes("Synthesizing")) {
        throw new Error(page.text.slice(0, 400));
      }
      const partial = page.text.match(/(\d+) of (\d+) passages ready/);
      if (!streamed && partial && Number(partial[1]) < Number(partial[2]) && page.src.endsWith("/0")) {
        streamed = partial[0];
      }
      return page.text.match(/Ready to listen · (\d+) passages/);
    }, SYNTHESIS_TIMEOUT_MS);
    if (!streamed) throw new Error("the player never opened before synthesis finished");
    console.log(`  playable while preparing: ${streamed}`);
    console.log(`  ${ready[0]}`);

    step("loading the first passage from the loopback audio server");
    let mediaState = null;
    const audio = await waitFor("audio metadata", async () => {
      // On a timeout the error shows the last state, so a failure says
      // whether the element was missing, stuck loading, or reported an error.
      mediaState = await run(`
        const audio = document.querySelector("audio");
        const status = document.querySelector(".player-status, [role='status']");
        return {
          present: Boolean(audio),
          readyState: audio?.readyState ?? null,
          networkState: audio?.networkState ?? null,
          error: audio?.error ? audio.error.code : null,
          duration: Number.isFinite(audio?.duration) ? audio.duration : null,
          src: audio?.currentSrc ?? "",
          status: status?.textContent?.trim() ?? "",
        };
      `);
      return mediaState.readyState >= 1 && mediaState.duration > 0 ? mediaState : null;
    }).catch((error) => {
      throw new Error(`${error.message}; media state ${JSON.stringify(mediaState)}`);
    });
    if (!/^http:\/\/127\.0\.0\.1:\d+\/v1\/[0-9a-f]{64}\/[0-9a-f]{64}\/0$/.test(audio.src)) {
      throw new Error(`unexpected audio source ${audio.src}`);
    }
    console.log(`  passage 1: ${audio.duration.toFixed(2)} s`);

    step("highlighting the spoken passage in the reading view");
    await click("button[title='Reading view']");
    const spoken = await waitFor("the highlighted passage", async () =>
      run(`const mark = document.querySelector("mark.reader-spoken"); return mark && mark.textContent;`));
    if (!spoken.startsWith("Sonara end-to-end check")) {
      throw new Error(`the first passage should be highlighted, got ${JSON.stringify(spoken)}`);
    }
    console.log(`  highlighted: "${spoken.trim()}"`);
    await click("button[aria-label='Listen from paragraph 2']");
    await waitFor("the second passage to be highlighted", async () =>
      (await run(`return document.querySelector("mark.reader-spoken")?.textContent ?? ""`)).startsWith("The library reopened"))
      .catch(async (error) => {
        // Failed once in CI (1 run in 25) with no clue to why: say whether the
        // click reached the player, which passage it is on, and what is marked.
        const state = await run(`const audio = document.querySelector("audio");
          return { time: audio?.currentTime, paused: audio?.paused, error: audio?.error?.code ?? null,
            src: audio?.currentSrc?.split("/").at(-1), mark: document.querySelector("mark.reader-spoken")?.textContent ?? null,
            button: Boolean(document.querySelector("button[aria-label='Listen from paragraph 2']")),
            status: document.querySelector(".player-status, [role='status']")?.textContent?.trim() ?? "" };`);
        throw new Error(`${error.message}; ${JSON.stringify(state)}`);
      });

    step("highlighting the spoken word as the passage plays");
    // Stock Piper voices report no word alignments, so the times are
    // estimated: off until asked for, and the button says so.
    const estimated = await run(`const button = [...document.querySelectorAll("button")].find((b) => b.textContent === "Highlight words estimated");
      if (!button) return null;
      const before = button.getAttribute("aria-pressed");
      button.click();
      return before;`);
    if (estimated !== "false") throw new Error(`expected an "estimated" word toggle that starts off, got ${estimated}`);
    const seen = [];
    await waitFor("the spoken word to move on", async () => {
      const word = await run(`return document.querySelector("mark.reader-spoken .reader-word")?.textContent ?? ""`);
      if (word && word !== seen.at(-1)) seen.push(word);
      return seen.length >= 3;
    }).catch(async (error) => {
      const state = await run(`const audio = document.querySelector("audio");
        return { time: audio?.currentTime, paused: audio?.paused, mark: document.querySelector("mark.reader-spoken")?.outerHTML,
          toggle: Boolean([...document.querySelectorAll("button")].find((b) => b.textContent.startsWith("Highlight words")) };`);
      throw new Error(`${error.message}; seen ${JSON.stringify(seen)}; ${JSON.stringify(state)}`);
    });
    const passage = "The library reopened this file, and Piper read it aloud on this device.".split(" ");
    if (!seen.every((word) => passage.includes(word))) {
      throw new Error(`highlighted words outside the passage: ${JSON.stringify(seen)}`);
    }
    if (passage.indexOf(seen[0]) >= passage.indexOf(seen.at(-1))) {
      throw new Error(`the highlight did not move forward: ${JSON.stringify(seen)}`);
    }
    console.log(`  words in order: ${seen.join(" → ")}`);
    await click("button[title='Home']");

    step("checking the library recorded the finished document");
    await click("button[title='Library']");
    await waitFor("the reader action", async () => (await bodyText()).includes("Open reader"));

    step("measuring local storage in Settings");
    // Close the library drawer opened above.
    await run(`document.querySelector(".modal-backdrop")?.click(); return true;`);
    await click("button.rail-nav-item[title='Settings']");
    const storage = await waitFor("storage sizes", async () => {
      // The Storage section's rows (the Memory section uses the same layout).
      const rows = await run(`const title = [...document.querySelectorAll(".settings-section-title")].find((t) => t.textContent === "Storage"); return [...(title?.closest(".settings-section")?.querySelectorAll(".storage-row") ?? [])].map((row) => row.innerText.replace(/\\s+/g, " "))`);
      return rows.length === 3 && rows.every((row) => !row.includes("…")) ? rows : null;
    });
    // Synthesis filled the audio cache and the session.
    if (!/Audio cache.*\d+(\.\d)? [KMG]?B · \d+ files?/.test(storage[0]) || /Empty/.test(storage[2])) {
      throw new Error(`unexpected storage sizes ${JSON.stringify(storage)}`);
    }
    console.log(`  ${storage[0].replace(/Synthesized.*?again\. /, "")}`);

    const gguf = process.env.SONARA_E2E_LLAMA_GGUF;
    if (gguf) {
      step("streaming an assistant answer from llama-server");
      await run(`document.querySelector(".modal-backdrop")?.click(); return true;`);
      llama = spawn("llama-server", ["--host", "127.0.0.1", "--port", String(LLAMA_PORT), "-m", gguf, "-c", "4096"], { stdio: "ignore" });
      await waitFor("llama-server", async () => (await fetch(`http://127.0.0.1:${LLAMA_PORT}/health`)).ok, 120_000);
      await run(`localStorage.setItem("sonara-llm-config-v1", JSON.stringify({
        provider: "llama_cpp", endpoint: "http://127.0.0.1:${LLAMA_PORT}/v1", model: "local", maxTokens: 300, temperature: 0.2,
      })); return true;`);
      await click("button[title='Assistant']");
      const box = await waitFor("the question box", () =>
        webdriver("POST", `/session/${session}/element`, { using: "css selector", value: "textarea" }));
      await webdriver("POST", `/session/${session}/element/${Object.values(box)[0]}/value`, {
        text: "What did Piper do with this file? Answer in two sentences.",
      });
      await click("button[title='Send message']");
      let partial = "";
      const answer = await waitFor("the finished answer", async () => {
        const state = await run(`return {
          streaming: document.querySelector("[data-testid='streaming-answer']")?.innerText ?? "",
          answers: [...document.querySelectorAll(".assistant-bubble-bot .bubble-body")].map((body) => body.innerText),
          busy: Boolean(document.querySelector("button[aria-label='Stop the answer']")),
        }`);
        if (state.streaming && state.streaming.length > partial.length) partial = state.streaming;
        return !state.busy && !state.streaming && state.answers.at(-1);
      }, 180_000);
      if (!partial) throw new Error("the answer appeared only when complete");
      if (/Unable to complete|Error/.test(answer)) throw new Error(answer);
      console.log(`  streamed ${partial.length} characters before the answer was complete`);
      console.log(`  answer: ${answer.replace(/\s+/g, " ").slice(0, 160)}`);
    }

    step("checking the version 2 data layout on disk");
    checkDataLayout(appData);
    console.log("Desktop smoke test passed.");
  } finally {
    if (session) await webdriver("DELETE", `/session/${session}`).catch(() => {});
    driver.kill();
    llama?.kill();
    rmSync(dataHome, { recursive: true, force: true });
  }
}

main().catch((error) => {
  console.error(`Desktop smoke test failed: ${error.message}`);
  process.exit(1);
});
