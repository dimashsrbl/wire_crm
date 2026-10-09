"""Клик по имени загруженного файла открывает его, чтобы сразу проверить, что загрузили то самое."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "frontend" / "static" / "styles.css").read_text(encoding="utf-8")
DZ = (ROOT / "frontend" / "static" / "dropzone.js").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    """Тело функции от объявления до следующего объявления верхнего уровня."""
    start = APP.index(f"function {name}(")
    rest = APP[start + 10 :]
    end = rest.find("\nfunction ")
    alt = rest.find("\nasync function ")
    if alt != -1 and (end == -1 or alt < end):
        end = alt
    return rest[:end] if end != -1 else rest


def test_preview_helper_exists_and_uses_authorized_fetch():
    body = _fn("openFilePreview")
    assert "headers: authHeaders()" in body
    assert 'credentials: "same-origin"' in body
    assert "showBlobPreview(await res.blob(), filename)" in body


def test_images_open_in_modal_and_other_files_in_new_tab():
    body = _fn("showBlobPreview")
    assert 'data.type.startsWith("image/")' in body
    assert "openModal(" in body
    assert 'window.open(objUrl, "_blank", "noopener")' in body


def test_generic_octet_stream_is_retyped_so_browser_previews_instead_of_downloading():
    """Большинство эндпоинтов отдают octet-stream — иначе вкладка просто скачает файл."""
    body = _fn("showBlobPreview")
    assert 'data.type === "application/octet-stream"' in body
    assert "new Blob([await data.arrayBuffer()], { type: wanted })" in body
    assert '"application/pdf"' in APP.split("const PREVIEW_MIME_BY_EXT")[1][:400]


def test_blob_urls_are_tracked_and_revoked():
    body = _fn("showBlobPreview")
    assert "secureObjectUrls.add(objUrl)" in body
    assert "URL.revokeObjectURL(objUrl)" in body


def test_selected_but_not_uploaded_file_can_be_checked():
    """Файл выбран в поле, но ещё не загружен — его тоже нужно уметь открыть."""
    assert "async function openLocalFilePreview(file)" in APP
    assert "showBlobPreview(file, file.name)" in APP
    assert "window.openLocalFilePreview(file)" in DZ
    assert "function renderSelected(input)" in DZ
    assert 'input.addEventListener("change", () => renderSelected(input))' in DZ


def test_selected_list_does_not_reopen_file_picker():
    """Список лежит внутри label — клик по имени не должен снова открывать выбор файла."""
    assert 'list.addEventListener("click", (e) => e.stopPropagation())' in DZ
    assert "e.stopPropagation();" in DZ


def test_stale_selected_lists_are_cleaned_up():
    assert "if (!list.__dzLive) list.remove();" in DZ


def test_selected_list_styles_exist():
    assert ".wt-dz-files {" in CSS
    assert ".wt-dz-file-name {" in CSS


def test_filename_is_a_link_and_download_stays_separate():
    body = _fn("fileActionLinks")
    assert "fileOpenLink(url, filename, label)" in body
    assert "downloadBlob(" in body


def test_compact_form_keeps_actions_when_name_is_rendered_next_to_it():
    """Чат, согласования и лента проектов печатают имя отдельно — там остаются [открыть | скачать]."""
    body = _fn("fileActionLinks")
    assert 'if (label === "") {' in body
    assert ">открыть</a>" in body


def test_lists_where_name_is_separate_make_that_name_clickable():
    assert '<span class="chat-msg-file-name">📎 ${fileOpenLink(url, a.name)}</span>' in APP
    assert '<span class="pill pill-ok">${fileOpenLink(a.url' in APP
    assert "project-feed-file-name\">${fileOpenLinkHtml(" in APP


def test_checklist_files_are_clickable():
    assert APP.count('<span>📎 ${fileOpenLink(a.url, a.name)}</span>') == 2  # проекты и дерево заявки


def test_appendix_thumbnails_open_through_preview_not_raw_link():
    assert APP.count("${attachmentThumbLink(a.url") == 3  # NCR, DR, RW
    assert 'target="_blank" rel="noopener"><img' not in APP


def test_ack_order_file_can_be_opened_before_sending():
    assert "openFilePreview(${JSON.stringify(doc.order_file_url)}" in APP


def test_old_tab_only_helper_is_gone():
    assert "openBlobInTab" not in APP


def test_preview_styles_exist():
    assert ".file-open-link {" in CSS
    assert ".file-preview-image {" in CSS
    assert ".att-thumb {" in CSS
