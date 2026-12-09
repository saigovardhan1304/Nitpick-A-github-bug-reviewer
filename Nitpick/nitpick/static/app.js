"use strict";

const byId = (id) => document.getElementById(id);
const element = (tag, text, className) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
};
const diff = byId("diff");
const output = byId("results");
const run = byId("run");
let mode = "diff";
let version = 0;
let busy = false;
let highlightFrame = 0;

function highlight() {
  const text = diff.value;
  const lines = text.split("\n");
  if (lines.length > 1 && lines.at(-1) === "") lines.pop();
  const basic = lines.length > 1800 || text.length > 85000;
  byId("diff-box").classList.toggle("basic", basic);
  byId("paint").replaceChildren();
  if (!basic) {
    const content = document.createDocumentFragment();
    for (const line of lines) {
      let color = "";
      if (/^(--- |\+\+\+ |diff --git )/.test(line)) color = "hl-path";
      else if (line.startsWith("+")) color = "hl-add";
      else if (line.startsWith("-")) color = "hl-del";
      else if (/^(@@|new file|index )/.test(line)) color = "hl-meta";
      content.append(element("span", line + "\n", color));
    }
    byId("paint").append(content);
  }
  byId("gutter").textContent = basic
    ? ""
    : lines.map((_, i) => i + 1).join("\n") + "\n";
  byId("size").textContent = (new Blob([text]).size / 1024).toFixed(1) + " KiB";
  syncScroll();
}
function syncScroll() {
  byId("gutter").scrollTop = diff.scrollTop;
  byId("paint").scrollTop = diff.scrollTop;
  byId("paint").scrollLeft = diff.scrollLeft;
}
function announcement(message) {
  byId("status").textContent = message;
}
function errorMessage(message) {
  byId("error").textContent = message;
  byId("error").hidden = !message;
}
function clearResults(message) {
  output.replaceChildren(element("p", message, "empty"));
  byId("state").textContent = "";
}
function edited() {
  version++;
  errorMessage("");
  clearResults("Run a review to see findings for this input.");
}
function selectMode(next) {
  if (next !== mode) edited();
  mode = next;
  const paste = mode === "diff";
  byId("paste-mode").setAttribute("aria-pressed", String(paste));
  byId("pr-mode").setAttribute("aria-pressed", String(!paste));
  byId("diff-box").hidden = !paste;
  byId("url-box").hidden = paste;
  byId("sample-menu").hidden = true;
  byId("sample").setAttribute("aria-expanded", "false");
}

function findingCard(f) {
  const card = element("article", undefined, "finding");
  const tags = element("div", undefined, "tags");
  const severity = ["high", "medium", "low"].includes(f.severity)
    ? f.severity
    : "low";
  tags.append(
    element("span", severity, "tag " + severity),
    element("span", f.category),
    element("span", f.file + ":" + f.line, "where"),
  );
  card.append(tags, element("h3", f.message), element("p", f.suggested_fix));
  return card;
}
function showReport(r, label) {
  errorMessage("");
  const stats = element("dl", undefined, "stats");
  for (const [name, value] of [
    ["Files reviewed", r.files_reviewed],
    ["Inline findings", r.inline.length],
    ["Summary items", r.summary.length],
  ]) {
    const group = element("div");
    const term = element("dt", name);
    const number = element("dd", String(value));
    group.append(term, number);
    stats.append(group);
  }
  output.replaceChildren(stats);
  if (r.inline.length) {
    const list = element("div", undefined, "result-list");
    r.inline.forEach((f) => list.append(findingCard(f)));
    output.append(list);
  } else {
    output.append(
      element(
        "p",
        r.summary.length
          ? "No inline findings."
          : "No findings from the enabled rules on the analyzed lines.",
        "empty",
      ),
    );
  }
  if (r.summary.length) {
    const group = element("details", undefined, "group");
    group.append(
      element("summary", "Low-severity summary (" + r.summary.length + ")"),
    );
    r.summary.forEach((f) => group.append(findingCard(f)));
    output.append(group);
  }
  const notes = [];
  if (r.python_hunks_skipped)
    notes.push(
      r.python_hunks_skipped + " Python hunk(s) skipped by syntax analysis.",
    );
  if (r.omitted_inline || r.omitted_summary)
    notes.push(
      "Additional findings omitted: " +
        r.omitted_inline +
        " inline, " +
        r.omitted_summary +
        " summary.",
    );
  for (const skip of r.skipped) notes.push(skip.file + " — " + skip.reason);
  if (notes.length) {
    const box = element("details", undefined, "group coverage");
    box.append(element("summary", "Coverage notes (" + notes.length + ")"));
    for (const note of notes) box.append(element("p", note));
    output.append(box);
  }
  byId("state").textContent = label;
  announcement(
    label +
      ". " +
      r.inline.length +
      " inline findings and " +
      r.summary.length +
      " summary items.",
  );
}

async function loadSample(name, initial = false) {
  selectMode("diff");
  const snapshot = ++version;
  try {
    const response = await fetch("/api/samples/" + name);
    if (!response.ok) throw Error();
    const { diff: text, report } = await response.json();
    if (snapshot !== version) return;
    diff.value = text;
    diff.scrollTop = diff.scrollLeft = 0;
    byId("filename").textContent = name + ".diff";
    highlight();
    showReport(report, "Sample review");
    if (!initial) diff.focus();
  } catch {
    if (snapshot === version)
      errorMessage("Sample unavailable. Paste a diff to continue.");
  }
}
async function submit() {
  if (busy) return;
  const text = mode === "diff" ? diff.value : byId("pr-url").value;
  if (!text.trim()) {
    errorMessage(
      mode === "diff"
        ? "Paste a diff or load a sample."
        : "Enter a public GitHub PR URL.",
    );
    (mode === "diff" ? diff : byId("pr-url")).focus();
    return;
  }
  if (mode === "diff" && new Blob([text]).size > 262144) {
    errorMessage("Diff exceeds 256 KiB. Select a smaller patch.");
    return;
  }
  const snapshot = ++version;
  busy = true;
  run.disabled = true;
  output.setAttribute("aria-busy", "true");
  clearResults("Review in progress…");
  announcement("Review in progress.");
  errorMessage("");
  try {
    const res = await fetch("/api/review/" + mode, {
      method: "POST",
      headers: { "Content-Type": "text/plain;charset=UTF-8" },
      body: text,
    });
    const data = await res.json();
    if (snapshot !== version) return;
    if (!res.ok) {
      errorMessage(data.detail || "Review unavailable.");
      clearResults("Review could not be completed.");
      return;
    }
    showReport(data, "Review complete");
  } catch {
    if (snapshot === version) {
      errorMessage(
        "Could not reach Nitpick. Check that the local server is running.",
      );
      clearResults("Review could not be completed.");
    }
  } finally {
    busy = false;
    run.disabled = false;
    output.setAttribute("aria-busy", "false");
  }
}

const examples = [
  {
    category: "bug",
    title: "A one-item order misses the discount",
    location: "pricing.py:2",
    code: "def has_discount(quantity):\n    return quantity > 1",
    finding:
      "The rule promises a discount from the first item. An order with quantity 1 currently gets none.",
    fix: "Use quantity >= 1 and test quantities 0, 1, and 2.",
  },
  {
    category: "bug",
    title: "An expired reservation still counts",
    location: "seats.py:2",
    code: "def seats_left(capacity, reservations):\n    return capacity - len(reservations)",
    finding:
      "The reservations collection includes expired holds. Counting all rows can mark an available seat as taken.",
    fix: "Count active reservations at the time of the check. Add a case with one expired hold.",
  },
  {
    category: "missing-test",
    title: "A retry can create two receipts",
    location: "test_receipts.py:2",
    code: "def test_receipt(service):\n    assert service.submit('order-7').ok",
    finding:
      "The example contract promises one receipt per order. A single successful submission leaves the retry path untested.",
    fix: "Submit the same order twice and assert that it has one stored receipt.",
  },
];
for (const item of examples) {
  const card = element("article", undefined, "example");
  card.append(
    element("div", item.category + "  /  " + item.location, "tags"),
    element("h2", item.title),
  );
  const more = element("details");
  more.append(
    element("summary", "View saved review"),
    element("pre", item.code),
    element("p", item.finding),
    element("p", item.fix),
  );
  card.append(more);
  byId("saved-list").append(card);
}
function navigate() {
  const examples = location.hash === "#examples";
  byId("workspace").hidden = examples;
  byId("examples").hidden = !examples;
  byId(examples ? "nav-ex" : "nav-work").setAttribute("aria-current", "page");
  byId(examples ? "nav-work" : "nav-ex").removeAttribute("aria-current");
}
byId("sample").addEventListener("click", () => {
  const menu = byId("sample-menu");
  menu.hidden = !menu.hidden;
  byId("sample").setAttribute("aria-expanded", String(!menu.hidden));
});
byId("load-cart").addEventListener("click", () => loadSample("cart"));
byId("load-clean").addEventListener("click", () => loadSample("clean"));
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !byId("sample-menu").hidden) {
    byId("sample-menu").hidden = true;
    byId("sample").setAttribute("aria-expanded", "false");
    byId("sample").focus();
  }
});
document.addEventListener("click", (e) => {
  if (!e.target.closest(".sample-control")) {
    byId("sample-menu").hidden = true;
    byId("sample").setAttribute("aria-expanded", "false");
  }
});
diff.addEventListener("input", () => {
  edited();
  byId("filename").textContent = "unified.diff";
  cancelAnimationFrame(highlightFrame);
  highlightFrame = requestAnimationFrame(highlight);
});
diff.addEventListener("scroll", syncScroll);
byId("pr-url").addEventListener("input", edited);
byId("pr-url").addEventListener("keydown", (e) => {
  if (e.key === "Enter") submit();
});
byId("paste-mode").addEventListener("click", () => {
  selectMode("diff");
  diff.focus();
});
byId("pr-mode").addEventListener("click", () => {
  selectMode("pr");
  byId("pr-url").focus();
});
run.addEventListener("click", submit);
window.addEventListener("hashchange", navigate);
navigate();
loadSample("cart", true);
