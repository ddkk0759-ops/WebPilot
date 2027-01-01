import {reportsView} from "./reports.js";
import {$} from "./ui.js";

const app = JSON.parse($("#record").textContent);
$("#record").remove();
const trials = app.archive.reduce((n, item) => n + item.report.trials.length, 0);
$("#created").textContent = `离线评测 · ${app.archive.length} 份报告 · ${trials} 次运行`;
let controller;
async function display() {
  controller?.abort();
  controller = new AbortController();
  if ($("#modal").open) $("#modal").close();
  const id = location.hash.slice(1).split("/")[1];
  await reportsView(app, controller.signal, id);
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", display);
await display();
