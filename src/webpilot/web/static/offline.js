import {runView} from "./run.js";
import {$, dateLabel} from "./ui.js";

const replay = JSON.parse($("#record").textContent);
$("#record").remove();
$("#created").textContent = dateLabel(replay.run.created_at);
document.title = "WebPilot · 离线回放 · " + replay.run.id.slice(0, 8);
await runView({replay}, new AbortController().signal, replay.run.id);
