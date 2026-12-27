# KALO: what to add next

The README now has a pitch, a real workspace image, the three implemented modes, an architecture diagram, Sarvam integration details, scoped validation, and service setup instructions.

## 1. Record a 60–90 second demo

This is the highest-value addition. Show the behavior that makes KALO useful, then use the town as visual context.

| Time | Show | Point to make |
| --- | --- | --- |
| 0–10 s | Workspace and a real coding task | “Ship the code. Keep the understanding.” |
| 10–30 s | A relaxed deadline and Teaching Mode | The agent implements; the developer explains the design. |
| 30–45 s | The same task with an urgent deadline | Delivery guardrails select Direct Helping. |
| 45–65 s | A short explanation, edited transcript, and reassessment | Show what evidence updates the topic estimate. |
| 65–90 s | Finished task, generated files, and test output | Close with a concrete result. |

Use actual recorded behavior. Keep API keys, private task content, session URLs, and credentials out of the recording. If audio is synthetic, label it. Keep the recording silent if narration is not needed.

Upload the video to a shareable destination and add a linked thumbnail below the README tagline. Add the demo button once the video exists.

## 2. Add screenshots of the learning interaction

The town screenshot establishes the setting. The next images should explain the differentiator:

- The same task under relaxed and urgent deadlines, with the resulting modes visible.
- An agent conversation showing a useful design question alongside implementation progress.
- A before/after reassessment showing the explanation, estimate, and confidence separately.

Use KALO branding consistently in the visible UI before recording those screens. Capture real results rather than inserting hypothetical scores into screenshots.

## 3. Make the demo accessible to someone else

Choose either a public demo URL or reproducible full-stack setup instructions before presenting KALO as a remotely usable app. Keep internal local demo links out of the README.

For a public demo, decide how to isolate visitor data, limit paid API use, and replace the prototype JSON store. For a local submission, document how to obtain and start every component, including the frontend and runner. The service-only instructions work independently of that larger setup.

## 4. Collect small, honest evidence

Start with three to five developers doing one unfamiliar task each. Record the actual sample size and distinguish observations from self-reported opinions.

- Could they explain the design and a failure mode after the task?
- Could they make one follow-up change without copying an answer?
- Did the questions help, interrupt, or arrive too late?
- Did the urgent setting remove teaching interruptions as expected?
- For voice, what did they say, what was transcribed, and what needed correction?

Publish only measurements collected. Keep the nine scripted mode scenarios separate from human learning results.

## 5. Finish the project identity

- Add maker/team credits and the exact hackathon track once confirmed.
- Choose a license before adding a license badge; check the terms applicable to every included component.
- Add a demo-video link and, when available, a public app link.
- Use test badges once a corresponding CI workflow exists.

Keep the first screen focused on the product promise and a real image. Add technical detail below the demo rather than making the introduction a list of frameworks.
