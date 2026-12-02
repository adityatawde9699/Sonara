# Sonara interface design

## Visual direction

Sonara is a listening workspace for long sessions: warm graphite surfaces, warm off-white text, and one amber accent for what is playing and for primary actions. Reading text is set in a serif, and the interface uses a sans. The current document and its player are the first thing a returning reader sees, and opening a document is the clear first action when nothing is open. The interface avoids decorative charts, fake waveforms, gradients, glows and invented metrics. It claims nothing the backend cannot do: word highlighting says when its timing is estimated, and the assistant says where passages go.

## Foundations

Dark is the default theme. Light (`html[data-theme="light"]`) uses the same amber. All tokens are CSS variables in `ui-react/src/index.css`.

| Token | Dark | Light | Use |
| --- | --- | --- | --- |
| `--bg` | `#161513` | `#f7f4ee` | Canvas |
| `--bg-deep` | `#12110f` | `#efe9df` | Navigation rail and player |
| `--card` | `#1c1a18` | `#fdfbf7` | Panels |
| `--raised` | `#262421` | `#efe9df` | Hovered and selected controls |
| `--paper` | `#1d1b18` | `#fdfbf7` | Reading surface |
| `--text` | `#efe9de` | `#1f1b16` | Main text |
| `--text-2` | `#aaa398` | `#5e554a` | Secondary text |
| `--hair` | text at 8% | text at 9% | Dividers |
| `--accent` | `#e39b3f` | `#e39b3f` | Playing passage, primary actions |
| `--accent-ink` | `#e8a654` | `#94500a` | Accent text that has to meet contrast on the surface |
| `--positive` / `--negative` | `#4cc38a` / `#e5484d` | `#16834a` / `#c62a2f` | Success and error states |
| `--page-sheet` | `#e9e1d1` | `#fffdf8` | Original PDF pages |

Type: **Inter** (variable) for the interface and **Newsreader** (variable) for reading text, both bundled through `@fontsource-variable`, so nothing is fetched from the network. Monospace uses the system's font. Spacing follows a 4/8 px rhythm, playback times use tabular numerals, and focus rings are always visible. Motion is short (150 ms for state changes, 320 ms to enter), and `prefers-reduced-motion` turns it off.

## Screens

- **Home:** the restored session and its player, opening a document (also by drag and drop, with an overlay), recent listening, and how Sonara works.
- **Library:** prepared documents, with search, a filter, favourites and reopening.
- **Reading view:** the extracted text with headings, lists, quotes and tables; the Contents outline; search and text size; the passage being read highlighted, and optionally the current word. For PDFs it reads page by page, with Go to page and a view of the original pages that outlines the passage being read. Clicking a paragraph listens from there.
- **Player:** play and pause, seeking within the passages that are ready, passage navigation, speed (0.7× to 1.5×), and retry or skip after an error. While speech is being prepared it shows the passages that are ready, and "Preparing passage N…" when it gets ahead of them.
- **Narration preview:** the original text beside what will be spoken.
- **Settings:** speech engine and voice, speech models (download, with each model's terms), voice variation, spoken-text adjustments, resource profile, speed presets, the assistant and its provider, storage, memory (Linux), desktop options (tray, notifications, global shortcuts, launch at login), and About with the version.
- **Assistant drawer:** answers and summaries that stream in, citations shown as page chips that open the passage, and a line saying where the question goes ("Answered on this device", or the provider's host).
- **Shortcuts:** the in-app keyboard reference.

## Figma

[Sonara — Local Listening Workspace](https://www.figma.com/design/OykNZUJvbXKQcMbwSO1Nqb) holds the original screen studies. They predate the current graphite-and-amber palette and the reading view's structure; the running app and `index.css` are the reference.
