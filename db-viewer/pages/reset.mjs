import { baseInfo } from "../base.mjs";
import { esc } from "../html.mjs";

export async function resetView() {
  const info = await baseInfo();
  if (!info) return `<h2>Reset to base</h2><p>No base is saved. Save one with <code>node base.mjs save</code>.</p>`;
  return `<h2>Reset to base</h2>
    <div class="card"><p>Base saved ${esc(info.saved)}.</p>
    <p>Every change made to the database since then will be removed: edits, new students, quiz results and chat messages.
    ${info.calendar ? "The calendar files go back too." : "Calendar files are not included."}</p>
    <p>One copy of the replaced data is kept, and the next reset overwrites it. Stop the app's services first. A reset can take a minute; leave the page open.</p>
    <form method="post" action="/reset"><label>Type <b>${esc(info.target)}</b> to confirm<br>
    <input name="confirm" autocomplete="off" required></label> <button class="danger">Reset to base</button></form></div>`;
}
