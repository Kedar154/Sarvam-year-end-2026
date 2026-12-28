# Classroom verification

Verified December 27, 2026 in the running browser application with Priya using GPT-5.6 Luna.

Teaching exchanges now appear in Classroom, a right-hand panel. The original task remains in main chat with a rectangular `used blackboard` card and a right arrow. Implementation task cards and normal completion updates stay in main chat.

## Browser checks

- Opened the existing linear-regression discussion from its blackboard card.
- Confirmed equal-width desktop panes: 441 pixels each at the test viewport.
- Confirmed teaching questions, explanations and human answers moved into Classroom without exposing injected teaching instructions.
- Closed and reopened Classroom; both the discussion and an unsent draft remained available. Cleared the temporary draft afterward.
- Sent a question about MAE, R² and the training-mean baseline from the Classroom composer. Priya's live response appeared in that Classroom, not the main conversation.
- Opened the app in a fresh page and verified the saved response could be reopened from the same card.
- Submitted a temporary ordinary dataset-splitting task with a 48-hour deadline. Classroom opened automatically without clicking its card, and Priya's question appeared there.
- Cancelled that temporary lesson from the Classroom composer. Priya acknowledged cancellation without implementing or delegating it.
- Verified the quest count stayed at nine and no quests were active after these checks.
- Left the user's linear-regression Classroom open.

## Automated checks

- Frontend suite: **1,028 passed**.
- Python service: **34 passed**.
- Rust teaching-stage test, including the Classroom discussion stage: **1 passed**.
- TypeScript check and Git whitespace checks passed.
- Both Rust runtime binaries built successfully.

The automated coverage includes transcript partitioning, preserving implementation results in main chat, reopening older discussions, conversation reconstruction, authenticated Classroom ownership, and keeping archived discussion separate from a different active lesson.

Classroom reuses the existing agent transcript, event stream and teaching state. It does not create an independent agent session or change the question-selection policy. On narrow screens the Classroom occupies the available chat width and can be closed to return to main chat. That narrow-screen fallback was not separately tested in a mobile browser.
