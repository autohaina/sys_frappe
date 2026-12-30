const STATUS_TEXT_FALLBACK = {
	400: "Bad Request",
	401: "Unauthorized",
	403: "Forbidden",
	404: "Not Found",
	408: "Request Timeout",
	413: "Payload Too Large",
	417: "Validation Failed",
	422: "Unprocessable Entity",
	429: "Too Many Requests",
	500: "Internal Server Error",
	502: "Bad Gateway",
	503: "Service Unavailable",
	504: "Gateway Timeout",
};

const HTML_ENTITIES = {
	"&nbsp;": " ",
	"&amp;": "&",
	"&lt;": "<",
	"&gt;": ">",
	"&quot;": '"',
	"&#39;": "'",
	"&#x27;": "'",
};

export function strip_html_to_text(input) {
	if (input === null || input === undefined) {
		return "";
	}
	const text = String(input)
		.replace(/<br\s*\/?>/gi, "\n")
		.replace(/<\/(p|div|li|tr|h[1-6])>/gi, "\n")
		.replace(/<[^>]*>/g, "")
		.replace(/&(nbsp|amp|lt|gt|quot|#39|#x27);/gi, (match) => {
			return HTML_ENTITIES[match.toLowerCase()] || match;
		});

	return text
		.split("\n")
		.map((line) => line.replace(/[ \t]+/g, " ").trim())
		.filter(Boolean)
		.join("\n");
}

export function parse_upload_response(response_text) {
	if (!response_text || typeof response_text !== "string") {
		return null;
	}
	try {
		const parsed = JSON.parse(response_text);
		return parsed && typeof parsed === "object" ? parsed : null;
	} catch (e) {
		return null;
	}
}

export function extract_server_error_message(error) {
	if (!error || typeof error !== "object") {
		return "";
	}

	const parts = [];
	const push_unique = (raw) => {
		const cleaned = strip_html_to_text(raw);
		if (cleaned && !parts.includes(cleaned)) {
			parts.push(cleaned);
		}
	};

	if (error._server_messages) {
		let messages = error._server_messages;
		if (typeof messages === "string") {
			try {
				messages = JSON.parse(messages);
			} catch (e) {
				messages = [messages];
			}
		}
		if (Array.isArray(messages)) {
			for (const entry of messages) {
				if (typeof entry === "string") {
					try {
						const parsed = JSON.parse(entry);
						if (parsed && typeof parsed === "object" && parsed.message) {
							push_unique(parsed.message);
						} else {
							push_unique(entry);
						}
					} catch (e) {
						push_unique(entry);
					}
				} else if (entry && typeof entry === "object" && entry.message) {
					push_unique(entry.message);
				}
			}
		}
	}

	if (!parts.length && error._error_message) {
		push_unique(error._error_message);
	}

	if (!parts.length && typeof error.exception === "string" && error.exception.trim()) {
		const exc = error.exception.trim();
		const sep_idx = exc.indexOf(": ");
		push_unique(sep_idx !== -1 ? exc.slice(sep_idx + 2) : exc);
	}

	if (!parts.length && typeof error.message === "string" && error.message.trim()) {
		push_unique(error.message);
	}

	return parts.join("\n");
}

// translate: pass the desk `__` so fixed hints follow the user language; server messages arrive translated
export function format_upload_error_message(xhr, parsed_error, translate = (text) => text) {
	const status = xhr && typeof xhr.status === "number" ? xhr.status : 0;
	const status_text = xhr && xhr.statusText ? String(xhr.statusText).trim() : "";
	const error =
		parsed_error !== undefined ? parsed_error : parse_upload_response(xhr && xhr.responseText);
	const server_message = extract_server_error_message(error);

	if (status === 0) {
		return status_text || translate("XMLHttpRequest Error");
	}

	if (status === 403) {
		const extra = [];
		const err_msg =
			error && error._error_message ? strip_html_to_text(error._error_message) : "";
		if (err_msg) {
			extra.push(err_msg);
		}
		if (server_message && !extra.includes(server_message)) {
			extra.push(server_message);
		}
		const not_permitted = `${translate("Not permitted")}.`;
		return extra.length ? `${not_permitted} ${extra.join("\n")}` : not_permitted;
	}

	if (status === 413) {
		return server_message || translate("Size exceeds the maximum allowed file size.");
	}

	if (server_message) {
		return `${status}: ${server_message}`;
	}

	const reason = status_text || translate(STATUS_TEXT_FALLBACK[status] || "Upload failed");
	return `${status}: ${reason}`;
}
