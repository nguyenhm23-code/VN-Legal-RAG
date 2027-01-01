const $ = id => document.getElementById(id);
const doc = $("doc"), page = $("page"), lines = $("lines"), scan = $("scan");
const message = $("message"), box = $("box"), viewer = $("viewer");
const upload = $("upload"), pdf = $("pdf");
const undo = $("undo");
let removed = [];
let books = [], book, number, data, dirty = false, busy = false, scale = 1;

async function request(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) throw Error((await response.json()).detail || "Không tải được tài liệu.");
  return response;
}

function refresh() {
  const disabled = busy || !data;
  upload.disabled = busy;
  doc.disabled = busy || !books.length;
  page.disabled = disabled;
  $("prev").disabled = disabled || number <= 1;
  $("next").disabled = disabled || number >= book.pages;
  $("approve").disabled = disabled || (!dirty && data.approved);
  $("draft").disabled = disabled || (!dirty && !data.approved);
  $("draft").textContent = data?.approved && !dirty ? "Chuyển về nháp" : "Lưu bản sửa";
  lines.inert = disabled;
  undo.disabled = disabled;
  undo.hidden = !removed.length;
  if (!data) return;
  $("progress").textContent = data.checked.length + " / " + book.pages + " trang đã kiểm tra";
  $("state").textContent = dirty ? "Chưa lưu" : data.approved ? "✓ Đã kiểm tra" :
    Object.keys(data.changes).length || removed.length ? "Bản nháp" : "Chưa kiểm tra";
  $("count").textContent = lines.querySelectorAll(".changed:not([hidden])").length + " dòng đã sửa" +
    (removed.length ? " · " + removed.length + " dòng đã bỏ" : "");
}

function fit(input) {
  input.style.height = "auto";
  input.style.height = input.scrollHeight + "px";
}

function highlight([x, y, right, bottom]) {
  const width = scan.naturalWidth * 72 / 160;
  const height = scan.naturalHeight * 72 / 160;
  Object.assign(box.style, {
    left: x / width * 100 + "%", top: y / height * 100 + "%",
    width: (right - x) / width * 100 + "%", height: (bottom - y) / height * 100 + "%"
  });
  box.hidden = false;
  viewer.scrollTop = box.offsetTop - viewer.clientHeight / 2;
  viewer.scrollLeft = box.offsetLeft + box.offsetWidth / 2 - viewer.clientWidth / 2;
}

function markDirty() {
  dirty = true;
  message.textContent = "";
  refresh();
}

function renderLine(line, index) {
  const row = document.createElement("div");
  row.className = "row";
  row.hidden = removed.includes(line.id);
  const label = document.createElement("span");
  label.textContent = index + 1;
  const input = document.createElement("textarea");
  input.rows = 1;
  input.dataset.id = line.id;
  input.setAttribute("aria-label", "Dòng " + (index + 1));
  input.value = data.changes[line.id] ?? line.original;
  input.onfocus = () => highlight(line.bbox);
  input.onclick = input.onfocus;
  const reset = document.createElement("button");
  reset.textContent = "↶";
  reset.title = "Khôi phục dòng OCR gốc";
  reset.setAttribute("aria-label", "Khôi phục dòng " + (index + 1));
  reset.onclick = () => {
    input.value = line.original;
    input.oninput();
    input.focus();
  };
  function mark() {
    reset.disabled = input.value === line.original;
    row.classList.toggle("changed", !reset.disabled);
  }
  input.oninput = () => {
    mark();
    fit(input);
    markDirty();
  };
  const remove = document.createElement("button");
  remove.className = "remove";
  remove.textContent = "×";
  remove.title = "Bỏ dòng " + (index + 1);
  remove.setAttribute("aria-label", remove.title);
  remove.onclick = () => {
    removed.push(line.id);
    row.hidden = true;
    box.hidden = true;
    markDirty();
  };
  mark();
  row.append(label, input, reset, remove);
  lines.append(row);
}

undo.onclick = () => {
  const id = removed.pop();
  const input = lines.querySelector(`textarea[data-id="${id}"]`);
  input.parentElement.hidden = false;
  fit(input);
  input.focus();
  markDirty();
};

function zoom(value) {
  scale = Math.max(1, Math.min(3, value));
  $("paper").style.width = scale * 100 + "%";
  $("zoom").textContent = Math.round(scale * 100) + "%";
  if (!box.hidden) viewer.scrollTop = box.offsetTop - viewer.clientHeight / 2;
}

async function openPage(target, n) {
  doc.value = target.id;
  page.value = n;
  if (busy || !Number.isInteger(n) || n < 1 || n > target.pages ||
      (dirty && !confirm("Bỏ các thay đổi chưa lưu để chuyển trang?"))) {
    doc.value = book.id;
    page.value = number;
    return;
  }
  busy = true;
  refresh();
  message.textContent = "Đang tải trang…";
  const path = "/api/ocr/" + target.id + "/" + n;
  try {
    const next = await (await request(path)).json();
    const blob = await (await request(path + "/image?digest=" + next.digest)).blob();
    const url = URL.createObjectURL(blob);
    const preview = new Image();
    preview.src = url;
    await preview.decode();
    if (scan.src) URL.revokeObjectURL(scan.src);
    scan.src = url;
    scan.hidden = false;
    data = next;
    removed = next.removed ?? [];
    book = target;
    number = n;
    dirty = false;
    page.max = book.pages;
    $("total").textContent = "/ " + book.pages;
    box.hidden = true;
    zoom(1);
    viewer.scrollTo(0, 0);
    lines.replaceChildren();
    data.lines.forEach(renderLine);
    lines.querySelectorAll("textarea").forEach(fit);
    lines.scrollTop = 0;
    message.textContent = book.old ? "OCR đã thay đổi. Hãy đối chiếu lại bản mới." :
      data.lines.length ? "" : "Trang này không có dòng OCR.";
    try {
      localStorage.setItem("ocr-position", JSON.stringify([book.id, n]));
    } catch {
      message.textContent = "Trình duyệt không cho phép ghi nhớ vị trí đọc.";
    }
  } catch (error) {
    message.textContent = error.message;
    if (book) {
      page.value = number;
      doc.value = book.id;
    }
  } finally {
    busy = false;
    refresh();
  }
}

async function save(approved) {
  const changes = {};
  const originals = new Map(data.lines.map(line => [line.id, line.original]));
  for (const input of lines.querySelectorAll(".row:not([hidden]) textarea")) {
    const id = input.dataset.id;
    if (input.value.includes("\n")) {
      input.focus();
      message.textContent = "Mỗi ô tương ứng một dòng gốc. Hãy bỏ ký tự xuống dòng.";
      return;
    }
    if (input.value !== originals.get(id)) changes[id] = input.value;
  }
  busy = true;
  refresh();
  message.textContent = "Đang lưu…";
  try {
    const response = await request("/api/ocr/" + book.id + "/" + number, {
      method:"PUT", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({revision:data.revision, changes, removed, approved})
    });
    data.revision = (await response.json()).revision;
    data.approved = approved;
    data.changes = changes;
    data.checked = data.checked.filter(n => n !== number);
    if (approved) data.checked.push(number);
    dirty = book.old = false;
    message.textContent = approved ? "Đã lưu và duyệt trang." : "Đã lưu bản nháp. Trang đang chờ duyệt.";
  } catch (error) {
    message.textContent = error.message;
  } finally {
    busy = false;
    refresh();
  }
}

async function uploadPdf(file) {
  if (busy || !file) return;
  if (!file.name.toLowerCase().endsWith(".pdf") && file.type !== "application/pdf") {
    message.textContent = "Hãy chọn file PDF.";
    return;
  }
  if (!file.size || file.size > 25 * 1024 * 1024) {
    message.textContent = "File PDF phải có dữ liệu và tối đa 25 MiB.";
    return;
  }
  busy = true;
  refresh();
  message.textContent = "Đang tải lên và chạy OCR cho " + file.name + "…";
  let item;
  try {
    const response = await request("/api/ocr", {
      method: "POST", headers: {"Content-Type": "application/pdf"}, body: file
    });
    item = await response.json();
    books.push(item);
    doc.add(new Option(item.id, item.id));
  } catch (error) {
    message.textContent = error.message;
  } finally {
    busy = false;
    refresh();
  }
  if (item) {
    message.textContent = "OCR xong. Bạn có thể chọn tài liệu mới ở cuối danh sách.";
    await openPage(item, 1);
  }
}

upload.onclick = () => pdf.click();
pdf.onchange = () => {
  const file = pdf.files[0];
  pdf.value = "";
  uploadPdf(file);
};
$("draft").onclick = () => save(false);
$("approve").onclick = () => save(true);
$("minus").onclick = () => zoom(scale - .25);
$("plus").onclick = () => zoom(scale + .25);
$("zoom").onclick = () => zoom(1);
$("prev").onclick = () => openPage(book, number - 1);
$("next").onclick = () => openPage(book, number + 1);
page.onchange = () => openPage(book, page.valueAsNumber);
page.onkeydown = event => { if (event.key === "Enter") page.blur(); };
doc.onchange = () => openPage(books.find(b => b.id === doc.value), 1);
window.onresize = () => lines.querySelectorAll("textarea").forEach(fit);
window.onbeforeunload = event => {
  if (dirty) {
    event.preventDefault();
    event.returnValue = true;
  }
};

async function start() {
  busy = true;
  refresh();
  try {
    books = await (await request("/api/ocr")).json();
  } finally {
    busy = false;
    refresh();
  }
  if (!books.length) {
    message.textContent = "Chọn Tải PDF lên để bắt đầu OCR (tối đa 25 MiB, 100 trang).";
    return;
  }
  for (const item of books) doc.add(new Option(item.id, item.id));
  let id, n;
  try {
    [id, n] = JSON.parse(localStorage.getItem("ocr-position") || "[]");
  } catch {
    // Storage can be disabled by the browser.
  }
  const last = books.find(item => item.id === id);
  await openPage(last || books[0], last && n <= last.pages ? n : 1);
}
start().catch(error => { message.textContent = error.message; });
