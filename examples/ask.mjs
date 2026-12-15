// Node 18+（自带 fetch），零依赖。
// 用法：node examples/ask.mjs "以太币最新价格"
//      环境变量 RAG_BASE / RAG_KEY 可覆盖默认值。
const BASE = (process.env.RAG_BASE || "http://127.0.0.1:8010").replace(/\/$/, "");
const KEY = process.env.RAG_KEY || "";

const question = process.argv.slice(2).join(" ") || "以太币最新价格";
const headers = { "Content-Type": "application/json" };
if (KEY) headers.Authorization = `Bearer ${KEY}`;

const res = await fetch(`${BASE}/v1/ask`, {
  method: "POST",
  headers,
  body: JSON.stringify({ question }),
});
if (!res.ok) {
  console.error("HTTP", res.status, await res.text());
  process.exit(1);
}
const data = await res.json();
console.log("回答：", data.answer);
console.log("方式：", data.mode, "｜耗时：", data.latency_s, "s");
data.sources?.forEach((s, i) => console.log(`[${i + 1}] ${s.pid}  ${s.text.slice(0, 80)}`));