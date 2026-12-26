/* Vendor portal chat page: the new messages come in every few seconds, the message goes out without a reload.
 *
 * A message that cannot be sent stays on the screen as "Not sent" with a button to try again; the same client id is
 * sent again, so it is saved once. Without this file the page still shows the chat (a reload shows what is new).
 */
(function () {
    "use strict";

    var ALLOWED = /\.(jpe?g|png|pdf|docx?|xlsx?)$/i;

    function el(tag, cls, text) {
        var node = document.createElement(tag);
        if (cls) {
            node.className = cls;
        }
        if (text !== undefined) {
            node.textContent = text;
        }
        return node;
    }

    // a short two-tone ping made in the browser; a browser that does not allow sound yet just stays silent
    var audio = null;
    function ping() {
        try {
            var Context = window.AudioContext || window.webkitAudioContext;
            if (!Context) {
                return;
            }
            audio = audio || new Context();
            if (audio.state === "suspended") {
                audio.resume();
            }
            var start = audio.currentTime;
            [880, 1175].forEach(function (frequency, index) {
                var at = start + index * 0.14;
                var tone = audio.createOscillator();
                var volume = audio.createGain();
                tone.type = "sine";
                tone.frequency.value = frequency;
                volume.gain.setValueAtTime(0.0001, at);
                volume.gain.exponentialRampToValueAtTime(0.25, at + 0.02);
                volume.gain.exponentialRampToValueAtTime(0.0001, at + 0.3);
                tone.connect(volume);
                volume.connect(audio.destination);
                tone.start(at);
                tone.stop(at + 0.32);
            });
        } catch (error) {
            /* no sound */
        }
    }

    function uid() {
        return "w" + Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
    }

    function formatTimes(root) {
        root.querySelectorAll("time[data-iso]").forEach(function (node) {
            var date = new Date(node.getAttribute("data-iso"));
            if (!isNaN(date)) {
                node.textContent = date.toLocaleString([], {dateStyle: "short", timeStyle: "short"});
            }
            node.removeAttribute("data-iso");
        });
    }

    function init(root) {
        var list = root.querySelector("#lm_chat_messages");
        var form = root.querySelector("#lm_chat_form");
        var texts = {};
        root.querySelectorAll("#lm_chat_i18n [data-key]").forEach(function (node) {
            texts[node.getAttribute("data-key")] = node.textContent;
        });
        var state = {
            last: parseInt(root.getAttribute("data-last-id"), 10) || 0,
            readonly: root.getAttribute("data-readonly") === "1",
            status: root.getAttribute("data-status") || "",
            busy: false,
            files: [],
        };
        var maxText = parseInt(root.getAttribute("data-max-text"), 10) || 1000;
        var maxFiles = parseInt(root.getAttribute("data-max-files"), 10) || 5;
        var maxBytes = parseInt(root.getAttribute("data-max-bytes"), 10) || 10485760;
        var seen = {};
        list.querySelectorAll("[data-id]").forEach(function (node) {
            seen[node.getAttribute("data-id")] = true;
        });
        formatTimes(list);
        list.scrollTop = list.scrollHeight;

        function build(message) {
            var row = el("div", "lm-chat-msg " + (message.auto ? "lm-chat-msg--system" : (message.mine ? "lm-chat-msg--mine" : "lm-chat-msg--other")));
            row.setAttribute("data-id", message.id);
            if (!message.auto && message.avatarUrl) {
                var avatar = el("img", "lm-chat-avatar");
                avatar.src = message.avatarUrl;
                avatar.alt = "";
                row.appendChild(avatar);
            }
            var bubble = el("div", "lm-chat-bubble");
            var meta = el("div", "lm-chat-meta");
            meta.appendChild(el("strong", "", message.senderName));
            meta.appendChild(document.createTextNode(" · "));
            var time = el("time", "", message.createdAt || "");
            time.setAttribute("data-iso", message.createdAt || "");
            meta.appendChild(time);
            bubble.appendChild(meta);
            if (message.text) {
                bubble.appendChild(el("div", "lm-chat-text", message.text));
            }
            if (message.files && message.files.length) {
                var files = el("div", "lm-chat-files");
                message.files.forEach(function (file) {
                    var link = el("a", "lm-chat-file");
                    link.href = file.url;
                    link.target = "_blank";
                    link.rel = "noopener";
                    if (file.isImage) {
                        var img = el("img", "lm-chat-image");
                        img.src = file.url;
                        img.alt = file.name;
                        link.appendChild(img);
                    } else {
                        link.appendChild(el("i", "fa fa-paperclip"));
                        link.appendChild(document.createTextNode(" " + file.name));
                    }
                    files.appendChild(link);
                });
                bubble.appendChild(files);
            }
            row.appendChild(bubble);
            return row;
        }

        function add(messages) {
            var added = false;
            var heard = false;
            messages.forEach(function (message) {
                var id = String(message.id);
                if (seen[id]) {
                    return;
                }
                seen[id] = true;
                if (!message.mine && !message.auto) {
                    heard = true;
                }
                var empty = list.querySelector("#lm_chat_empty");
                if (empty) {
                    empty.remove();
                }
                var pending = null;
                if (message.clientId) {
                    list.querySelectorAll("[data-client]").forEach(function (item) {
                        if (item.getAttribute("data-client") === message.clientId) {
                            pending = item;
                        }
                    });
                }
                var node = build(message);
                if (pending) {
                    pending.replaceWith(node);
                } else {
                    list.appendChild(node);
                }
                formatTimes(node);
                state.last = Math.max(state.last, parseInt(id, 10) || 0);
                added = true;
            });
            if (added) {
                list.scrollTop = list.scrollHeight;
            }
            if (heard && state.started) {
                ping();
            }
        }

        function checkThread(thread) {
            if (!thread) {
                return;
            }
            // closed, resolved, or the product went away: the page shows the new state
            if ((thread.readOnly ? "1" : "0") !== (state.readonly ? "1" : "0") || (thread.status || "") !== state.status) {
                window.location.reload();
            }
        }

        function poll() {
            if (document.hidden || state.busy) {
                return;
            }
            fetch(root.getAttribute("data-poll-url") + "?after=" + state.last, {credentials: "same-origin"})
                .then(function (response) { return response.ok ? response.json() : null; })
                .then(function (data) {
                    if (data) {
                        add(data.messages || []);
                        checkThread(data.thread);
                    }
                })
                .catch(function () { /* the next round tries again */ });
        }
        state.started = true;  // what was on the page when it opened makes no sound
        window.setInterval(poll, parseInt(root.getAttribute("data-interval"), 10) || 3000);
        document.addEventListener("visibilitychange", poll);

        if (!form) {
            return;
        }
        var box = form.querySelector("#lm_chat_text");
        var send = form.querySelector("#lm_chat_send");
        var count = form.querySelector("#lm_chat_count");
        var picked = form.querySelector("#lm_chat_picked");
        var input = form.querySelector("#lm_chat_files");
        var error = form.querySelector("#lm_chat_error");

        function showError(text) {
            error.textContent = text || "";
            error.classList.toggle("d-none", !text);
        }

        function refresh() {
            var length = box.value.trim().length;
            count.textContent = String(box.value.length);
            count.classList.toggle("text-danger", box.value.length > maxText);
            send.disabled = state.busy || box.value.length > maxText || (!length && !state.files.length);
            if (box.value.length > maxText) {
                showError(texts.too_long);
            } else if (error.textContent === texts.too_long) {
                showError("");
            }
        }

        function drawFiles() {
            picked.innerHTML = "";
            state.files.forEach(function (file, index) {
                var item = el("li", "d-flex align-items-center gap-2");
                item.appendChild(el("span", "", file.name));
                var remove = el("button", "btn btn-link btn-sm p-0", texts.remove);
                remove.type = "button";
                remove.addEventListener("click", function () {
                    state.files.splice(index, 1);
                    drawFiles();
                    refresh();
                });
                item.appendChild(remove);
                picked.appendChild(item);
            });
        }

        input.addEventListener("change", function () {
            showError("");
            Array.prototype.forEach.call(input.files, function (file) {
                if (state.files.length >= maxFiles) {
                    showError(texts.too_many);
                } else if (!ALLOWED.test(file.name)) {
                    showError(texts.type);
                } else if (file.size > maxBytes) {
                    showError(texts.too_big);
                } else {
                    state.files.push(file);
                }
            });
            input.value = "";
            drawFiles();
            refresh();
        });
        box.addEventListener("input", refresh);
        box.addEventListener("keydown", function (event) {
            if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !send.disabled) {
                form.requestSubmit();
            }
        });

        // a message waiting on the screen, with the way to send it again
        function pendingNode(clientId, text, files) {
            var node = build({id: "c-" + clientId, mine: true, senderName: "", text: text, files: [], createdAt: ""});
            node.setAttribute("data-client", clientId);
            node.removeAttribute("data-id");
            var bubble = node.querySelector(".lm-chat-bubble");
            bubble.querySelector(".lm-chat-meta").remove();
            files.forEach(function (file) {
                bubble.appendChild(el("div", "small", file.name));
            });
            return node;
        }

        function transmit(clientId, text, files, node) {
            var data = new FormData();
            data.append("csrf_token", root.getAttribute("data-csrf"));
            data.append("text", text);
            data.append("client_uid", clientId);
            files.forEach(function (file) { data.append("files", file, file.name); });
            state.busy = true;
            var status = node.querySelector(".lm-chat-state");
            if (status) {
                status.remove();
            }
            status = el("div", "lm-chat-state small text-muted", texts.sending);
            node.querySelector(".lm-chat-bubble").appendChild(status);
            return fetch(root.getAttribute("data-send-url"), {method: "POST", body: data, credentials: "same-origin"})
                .then(function (response) {
                    return response.json().then(function (body) { return {ok: response.ok, body: body}; });
                })
                .then(function (result) {
                    state.busy = false;
                    if (result.ok) {
                        add([result.body.message]);
                        if (node.parentNode) {
                            node.remove();
                        }
                        checkThread(result.body.thread);
                        return;
                    }
                    var reason = result.body && result.body.reason;
                    if (reason) {  // closed or read only: the page shows it
                        window.location.reload();
                        return;
                    }
                    fail(clientId, text, files, node, result.body && result.body.message);
                })
                .catch(function () {
                    state.busy = false;
                    fail(clientId, text, files, node);
                });
        }

        function fail(clientId, text, files, node, message) {
            var status = node.querySelector(".lm-chat-state");
            status.textContent = message || texts.not_sent;
            status.className = "lm-chat-state small text-danger";
            var retry = el("button", "btn btn-link btn-sm", texts.retry);
            retry.type = "button";
            retry.addEventListener("click", function () { transmit(clientId, text, files, node); });
            status.appendChild(retry);
            refresh();
        }

        form.addEventListener("submit", function (event) {
            event.preventDefault();
            if (send.disabled) {
                return;
            }
            var text = box.value.trim();
            var files = state.files.slice();
            var clientId = uid();
            var node = pendingNode(clientId, text, files);
            list.appendChild(node);
            list.scrollTop = list.scrollHeight;
            box.value = "";
            state.files = [];
            drawFiles();
            showError("");
            refresh();
            transmit(clientId, text, files, node);
        });
        refresh();
    }

    // every other page of the vendor portal: the number in the menu follows, with a ping and a note when it grows
    function watch() {
        var link = document.querySelector('a[href="/my/vendor/messages"]');
        if (!link) {
            return;
        }
        var known = null;
        function show(count, text) {
            var badge = link.querySelector(".lm-badge");
            if (count && !badge) {
                badge = el("span", "lm-badge lm-badge--primary ms-1");
                link.appendChild(badge);
            }
            if (badge) {
                badge.textContent = count || "";
                badge.style.display = count ? "" : "none";
            }
            if (known !== null && count > known) {
                ping();
                var note = el("a", "lm-chat-toast", text);
                note.setAttribute("href", "/my/vendor/messages");
                document.body.appendChild(note);
                window.setTimeout(function () { note.remove(); }, 7000);
            }
            known = count;
        }
        function check() {
            if (document.hidden) {
                return;
            }
            fetch("/my/vendor/messages/unread", {credentials: "same-origin"})
                .then(function (response) { return response.ok ? response.json() : null; })
                .then(function (data) {
                    if (data) {
                        show(data.unread || 0, data.text || "");
                    }
                })
                .catch(function () { /* the next round tries again */ });
        }
        var first = link.querySelector(".lm-badge");
        known = first ? parseInt(first.textContent, 10) || 0 : 0;
        window.setInterval(check, 10000);
    }

    function ready() {
        var root = document.getElementById("lm_chat");
        if (root) {
            init(root);
        } else {
            watch();
        }
    }
    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", ready);
    } else {
        ready();
    }
}());
