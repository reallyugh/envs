// Finish check, an extension for the Pi coding agent: the first time the model says it is done, it gets MESSAGE, once, and may then end.
// The text is the same for every task, and whether the work is right or wrong. It names no command, no object and no cause.
// "Once" means once per Pi process, so it is meant for one-shot runs (pi --print).
export const MESSAGE = `Before you finish, check your work once.
Look at the live cluster, not at the files: is every change you made in force there, and is the problem you were asked about gone?
Fix what is missing, within the task's rules. Then give your final report and say what you saw in the cluster.`;

// The limits of the measured runs (30 turns, 12 minutes). It does not ask when a run is already at them, so the question buys no extra budget.
// Change them to fit your own runs.
const MAX_TURNS = 30;
const MAX_SECONDS = 720;
const MIN_SECONDS_LEFT = 60; // less is too short for a look, a change and a report

export default function (pi: any) {
  const start = Date.now();
  let asked = false;
  let turns = 0;
  pi.on("turn_end", () => void turns++);
  pi.on("agent_before_settle", (event: any) => {
    const last = event.context.contextMessages.filter((m: any) => m.role === "assistant").pop();
    if (asked || event.continue || event.outcome !== "completed" || last?.stopReason !== "stop") return;
    if (turns >= MAX_TURNS || (Date.now() - start) / 1000 > MAX_SECONDS - MIN_SECONDS_LEFT) return;
    asked = true;
    return { entries: [...event.entries, { type: "custom_message", customType: "finish-check", content: MESSAGE, display: false }], continue: true };
  });
}
