const $ = selector => document.querySelector(selector);
const form = $("form");
const question = $("textarea");
const documents = $("#documents");
const submit = $("#ask");
const statusLine = $("#status");
const result = $("article");
const all = $("#all");

function selected() {
  return Array.from(documents.querySelectorAll("input:checked"), input => Number(input.value));
}

function update() {
  const count = selected().length;
  const total = documents.querySelectorAll("input").length;
  $("#count").textContent = total ? count + "/" + total : "";
  all.textContent = count === total ? "Bỏ chọn tất cả" : "Chọn tất cả";
  $("#hint").textContent = count ? "Đã chọn " + count + " tài liệu" : "Chọn tài liệu trước khi hỏi";
  submit.disabled = !count || !question.value.trim() || question.disabled;
}

function labelFor(doc) {
  return doc.document_number + " · " + (doc.language === "vi" ? "Tiếng Việt" : "Tiếng Anh");
}

async function loadDocuments() {
  documents.textContent = "Đang tải tài liệu…";
  try {
    const response = await fetch("/api/documents");
    if (!response.ok) throw new Error();
    const items = await response.json();
    documents.replaceChildren();
    for (const doc of items) {
      const label = document.createElement("label");
      const input = document.createElement("input");
      input.type = "checkbox";
      input.value = doc.index_id;
      label.append(input, labelFor(doc));
      documents.append(label);
    }
    all.hidden = !items.length;
    if (!items.length) documents.textContent = "Chưa có tài liệu để tra cứu.";
  } catch {
    documents.textContent = "Không tải được tài liệu. ";
    const retry = document.createElement("button");
    retry.textContent = "Thử lại";
    retry.onclick = loadDocuments;
    documents.append(retry);
  }
  update();
}

function showAnswer(data) {
  $("#answer").textContent = data.answer;
  const sources = $("#sources");
  sources.replaceChildren();
  for (const source of data.sources) {
    const item = $("#excerpt").content.cloneNode(true);
    const parts = [labelFor(source)];
    if (source.article) parts.push("Điều " + source.article);
    if (source.clause) parts.push("Khoản " + source.clause);
    item.querySelector("summary").textContent = parts.join(" · ");
    item.querySelector(".content").textContent = source.content;
    item.querySelector("a").href = source.source_url;
    sources.append(item);
  }
  result.hidden = false;
}

function clearResult() {
  result.hidden = true;
  statusLine.textContent = "";
  update();
}

documents.onchange = clearResult;
question.oninput = clearResult;
all.onclick = () => {
  const check = !!documents.querySelector("input:not(:checked)");
  documents.querySelectorAll("input").forEach(input => input.checked = check);
  clearResult();
};

form.onsubmit = async event => {
  event.preventDefault();
  if (submit.disabled) return;
  const payload = {question: question.value.trim(), index_ids: selected()};
  result.hidden = true;
  statusLine.textContent = "Đang tìm đoạn trích và soạn câu trả lời…";
  const controls = document.querySelectorAll("input, textarea, button");
  controls.forEach(control => control.disabled = true);
  try {
    const response = await fetch("/api/ask", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload)
    });
    const data = await response.json();
    if (!response.ok) {
      statusLine.textContent = typeof data.detail === "string" ? data.detail : "Kiểm tra câu hỏi và tài liệu đã chọn.";
      if (response.status === 422) await loadDocuments();
      return;
    }
    showAnswer(data);
    statusLine.textContent = "";
  } catch {
    statusLine.textContent = "Không nhận được phản hồi. Vui lòng thử lại.";
  } finally {
    controls.forEach(control => control.disabled = false);
    update();
  }
};

update();
loadDocuments();
