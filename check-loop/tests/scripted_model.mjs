// A stand-in for a model: a small local server that speaks the OpenAI chat format and gives fixed replies, one per request, whatever it is asked.
// A reply is {bash: "command"}, {say: "text"}, {say, cutOff: true} or {error: "text"}. After the last reply it repeats that one.
// Used by check_loop.test.mjs, and by e2e.sh as:  node scripted_model.mjs <folder with replies.json>
import { appendFileSync, readFileSync, writeFileSync } from "node:fs";
import http from "node:http";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

export async function serve(dir, replies, { usage = { prompt_tokens: 100, completion_tokens: 10, total_tokens: 110 }, settings = {} } = {}) {
  const requests = [];
  const server = http.createServer((req, res) => {
    let body = "";
    req.on("data", (d) => (body += d));
    req.on("end", () => {
      const reply = replies[Math.min(requests.length, replies.length - 1)];
      requests.push(body);
      appendFileSync(join(dir, "requests.jsonl"), body + "\n");
      if (reply.error) {
        res.writeHead(400, { "content-type": "application/json" });
        return res.end(JSON.stringify({ error: { message: reply.error } }));
      }
      res.writeHead(200, { "content-type": "text/event-stream" });
      const send = (choices, more = {}) =>
        res.write(`data: ${JSON.stringify({ id: "x", object: "chat.completion.chunk", created: 0, model: "scripted", choices, ...more })}\n\n`);
      const call = { index: 0, id: `call_${requests.length}`, type: "function", function: { name: "bash", arguments: JSON.stringify({ command: reply.bash }) } };
      send([{ index: 0, delta: reply.bash ? { role: "assistant", tool_calls: [call] } : { role: "assistant", content: reply.say }, finish_reason: null }]);
      send([{ index: 0, delta: {}, finish_reason: reply.bash ? "tool_calls" : reply.cutOff ? "length" : "stop" }]);
      if (usage) send([], { usage });
      res.end("data: [DONE]\n\n");
    });
  });
  await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
  // `dir` also serves as Pi's settings folder: PI_CODING_AGENT_DIR=<dir> pi --provider scripted --model scripted
  writeFileSync(join(dir, "settings.json"), JSON.stringify(settings));
  writeFileSync(join(dir, "models.json"), JSON.stringify({ providers: { scripted: {
    baseUrl: `http://127.0.0.1:${server.address().port}/v1`, api: "openai-completions", apiKey: "none",
    models: [{ id: "scripted", contextWindow: 128000, maxTokens: 4000 }] } } }));
  return { requests, close: () => (server.closeAllConnections(), server.close()) };
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href)
  await serve(process.argv[2], JSON.parse(readFileSync(join(process.argv[2], "replies.json"), "utf8")));
