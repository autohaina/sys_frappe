import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

// package.json has no "type": "module", so Node 18 cannot import the ES module source by path
const source = await readFile(
  new URL("./upload_error.js", import.meta.url),
  "utf8"
);
const {
  extract_server_error_message,
  format_upload_error_message,
  parse_upload_response,
  strip_html_to_text,
} = await import(`data:text/javascript,${encodeURIComponent(source)}`);

test("strip_html_to_text converts breaks and strips tags safely", () => {
  assert.equal(
    strip_html_to_text("第一行<br><b>第二行</b> &amp; 第三行"),
    "第一行\n第二行 & 第三行"
  );
});

test("417 with HTTP/2 empty statusText displays Frappe _server_messages", () => {
  const responseText = JSON.stringify({
    exc_type: "ValidationError",
    exception:
      "frappe.exceptions.ValidationError: This PDF cannot be uploaded as it contains unsafe content.",
    _server_messages: JSON.stringify([
      JSON.stringify({
        message: "This PDF cannot be uploaded as it contains unsafe content.",
        title: "Message",
        indicator: "red",
      }),
    ]),
  });

  const xhr = { status: 417, statusText: "", responseText };
  assert.equal(
    format_upload_error_message(xhr),
    "417: This PDF cannot be uploaded as it contains unsafe content."
  );
});

test("417 without _server_messages falls back to exception message", () => {
  const responseText = JSON.stringify({
    exception: "frappe.exceptions.ValidationError: 文件格式不允许",
  });
  const xhr = { status: 417, statusText: "", responseText };
  assert.equal(format_upload_error_message(xhr), "417: 文件格式不允许");
});

test("417 with HTTP/2 empty statusText and non-JSON body never renders empty colon", () => {
  const xhr = {
    status: 417,
    statusText: "",
    responseText: "<html>Error</html>",
  };
  assert.equal(format_upload_error_message(xhr), "417: Validation Failed");
});

test("403 handles non-JSON body without throwing and includes server messages when present", () => {
  assert.equal(
    format_upload_error_message({
      status: 403,
      statusText: "",
      responseText: "Forbidden",
    }),
    "Not permitted."
  );

  const responseText = JSON.stringify({
    _error_message: "Insufficient Permission",
    _server_messages: JSON.stringify([
      JSON.stringify({ message: "需要写权限" }),
    ]),
  });
  assert.equal(
    format_upload_error_message({ status: 403, statusText: "", responseText }),
    "Not permitted. Insufficient Permission\n需要写权限"
  );
});

test("413 uses server size limit message when available, otherwise default", () => {
  assert.equal(
    format_upload_error_message({
      status: 413,
      statusText: "",
      responseText: "Request Entity Too Large",
    }),
    "Size exceeds the maximum allowed file size."
  );

  const responseText = JSON.stringify({
    _server_messages: JSON.stringify([
      JSON.stringify({
        message:
          "File size exceeded the maximum allowed size of 50.0 MB.<br>请压缩后重试",
      }),
    ]),
  });
  assert.equal(
    format_upload_error_message({ status: 413, statusText: "", responseText }),
    "File size exceeded the maximum allowed size of 50.0 MB.\n请压缩后重试"
  );
});

test("status 0 reports XMLHttpRequest Error or statusText", () => {
  assert.equal(
    format_upload_error_message({ status: 0, statusText: "" }),
    "XMLHttpRequest Error"
  );
  assert.equal(
    format_upload_error_message({ status: 0, statusText: "Network Error" }),
    "Network Error"
  );
});

test("parse_upload_response and extract_server_error_message handle malformed inputs", () => {
  assert.equal(parse_upload_response("not-json"), null);
  assert.equal(extract_server_error_message(null), "");
});

test("fixed hints go through translate while server messages stay untouched", () => {
  const zh = {
    "Not permitted": "不允许",
    "Size exceeds the maximum allowed file size.":
      "大小超过了允许的最大文件大小。",
  };
  const translate = (text) => zh[text] || text;
  const format = (status, body) =>
    format_upload_error_message(
      { status, statusText: "", responseText: JSON.stringify(body) },
      undefined,
      translate
    );

  assert.equal(format(413, {}), "大小超过了允许的最大文件大小。");
  assert.equal(
    format(403, { _error_message: "需要写权限" }),
    "不允许. 需要写权限"
  );
  assert.equal(
    format(417, { exception: "ValidationError: Not permitted" }),
    "417: Not permitted"
  );
});
