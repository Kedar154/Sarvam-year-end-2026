# Kalo hackathon website

A standalone, responsive website with light/dark themes, an interactive workspace preview, product screenshot tour, deadline policy demo, concept map, searchable toolkit, YouTube walkthrough, and a full demo workspace.

## Open locally

From this folder in PowerShell:

```powershell
npm start
```

Then open http://127.0.0.1:4173. There are no npm dependencies to install. Alternatively, open `index.html` directly; all site assets and fonts are local. Video playback needs an internet connection. Clipboard copy works best on localhost or HTTPS.

Open `demo.html` for the agent workspace, or `demo.html?view=classroom` to start with the learning flow. Both routes use the same connected demo session.

## Publish

Deploy this folder as a static website on your chosen host. There is no build step. The publish directory is the folder containing `index.html`. Do not upload any product API keys. The website makes no Sarvam calls.

### Existing GitHub repo + Vercel

This site can live in a top-level `live_link/` folder alongside `kalo/`, `workspace/`, and `docs/` in the existing repository. No separate GitHub repository is needed.

Import the existing repo into a Vercel project and configure:

| Setting | Value |
| --- | --- |
| Root Directory | `live_link` |
| Framework Preset | Other |
| Build Command | Empty |
| Install Command | Empty |
| Output Directory | `.` |

The included `vercel.json` specifies static serving with no build. This deploys the marketing site and browser demo; it does not host the Rust/Postgres/agent workspace backend. The deployment is limited to this folder; the full product stays in the adjacent source folders.

## Contents

- `index.html`: website sections and accessible demo dialog.
- `styles.css`: responsive design, local fonts, light/dark theme, reduced motion.
- `app.js`: tour, theme, toolkit filtering, policy preview and curated demo.
- `demo.html`, `workspace.css`, `workspace.js`: app-style Home, agents, chat, task board/rooms, Classroom, Experience, pages, town and guide.
- `product-ui.css`: product-matched colors, compact shell, six-status task board, task intake, chat and Classroom layouts, and Experience styling, based on the actual workspace components.
- `portraits.js`, `assets/riso/`: the repository's portrait compositor and artwork for sample agent portraits. Sample identities differ from the user's local agent IDs.
- `town.js`, `town.css`, `assets/town/`: playable Town built from the repository's canvas engine, world/district generators, pathfinding, and sprite artwork. Supports WASD/arrow movement, Shift to run, click/tap to walk, roaming agents, minimap, pause, day/night lighting, and workspace interactions. Library and campus shortcuts travel to their districts; agent visits open scripted demo chat.
- `demo-data.js`: icons, curated scenarios, and the product's full 14-domain / 52-subtopic / 156-concept taxonomy.
- `assets/`: product screenshots, agent artwork, favicon and local fonts.
- `serve.mjs`: optional local server, bound to loopback only.

The demo uses curated task questions and illustrative profiles. It does not generate or execute code, infer real skill scores, or connect to a live workspace. Independent answers, hinted answers, explanation exposure, AI-resolved decisions, and unscored custom reasoning are recorded separately. The sample agent handoff is advanced explicitly by the visitor. Reset clears the demo session.

The theme preference is saved in localStorage. Demo notes, agent CLI choices, and session evidence are saved in sessionStorage so they survive a reload in the same tab. The completed K logo is supplied as a crisp SVG, matched to the fully revealed mark in the user-provided video.

The workspace demo opens in the product's plum dark theme by default and keeps its theme preference separately from the marketing website. The task intake preserves the product's deadline, task type, impact, persistent reasoning and handoff controls. Curated scenarios and the sample learning profile are labelled as demo controls. Persistent reasoning does not execute a background agent in this website.

Production: https://kalo-tan.vercel.app/

The first deployment used Vercel folder upload because the connected GitHub installation could not import the repository owner. Future commits are not automatically deployed until that integration has access; upload the current `live_link` folder to the existing `kalo` project to update it manually.

Repository: https://github.com/Kedar154/Sarvam-year-end-2026

Walkthrough: https://www.youtube.com/watch?v=zZN5kBWGkuk
