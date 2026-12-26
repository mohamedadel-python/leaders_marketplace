/** @odoo-module **/
import { Component, onMounted, onPatched, onWillUnmount, useEffect, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { rpc } from "@web/core/network/rpc";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

const MAX_TEXT = 1000;
const MAX_FILES = 5;
const MAX_BYTES = 10 * 1024 * 1024;
const ENDINGS = ["jpg", "jpeg", "png", "pdf", "doc", "docx", "xls", "xlsx"];
const POLL_MS = 5000;

// the conversation of a chat and its box to write, inside the form
export class LeadersChat extends Component {
    static template = "leaders_marketplace.LeadersChat";
    static props = { ...standardFieldProps };

    setup() {
        this.bus = useService("bus_service");
        this.list = useRef("list");
        this.state = useState({
            messages: [], canWrite: false, info: "", text: "", files: [], sending: false, error: "", loaded: false,
        });
        this.maxText = MAX_TEXT;
        this.lastId = 0;
        this.stick = true;
        this.onBus = (payload) => {
            if (String(payload.threadId) === String(this.threadId)) {
                this.poll();
            }
        };
        onMounted(() => {
            this.bus.subscribe("leaders_chat/message", this.onBus);
            this.timer = setInterval(() => this.poll(), POLL_MS);
        });
        onWillUnmount(() => {
            clearInterval(this.timer);
            this.bus.unsubscribe("leaders_chat/message", this.onBus);
            if (window.lmChatOpen === this.threadId) {
                window.lmChatOpen = null;
            }
        });
        useEffect(() => {
            this.reset();
        }, () => [this.props.record.resId]);
        useEffect(() => {
            if (this.state.loaded) {
                this.poll();  // a status button was pressed: the box may open or close
            }
        }, () => [this.props.record.data.state]);
        onPatched(() => {
            const box = this.list.el;
            if (box && this.stick) {
                box.scrollTop = box.scrollHeight;
            }
        });
    }

    get threadId() {
        return this.props.record.resId;
    }

    reset() {
        this.state.messages = [];
        this.state.loaded = false;
        this.state.error = "";
        this.lastId = 0;
        this.stick = true;
        window.lmChatOpen = this.threadId;
        if (this.threadId) {
            this.poll();
        }
    }

    async poll() {
        const id = this.threadId;
        if (!id || this.polling) {
            return;
        }
        this.polling = true;
        try {
            const data = await rpc("/leaders/chat/backend/poll", { thread_id: id, after: this.lastId });
            if (id !== this.threadId) {
                return;
            }
            this.state.canWrite = data.canWrite;
            this.state.info = data.info;
            this.add(data.messages);
            this.state.loaded = true;
        } catch (error) {
            // the connection is down for a moment: the next round tries again
        } finally {
            this.polling = false;
        }
    }

    add(messages) {
        for (const message of messages) {
            if (!this.state.messages.some((m) => m.id === message.id)) {
                this.state.messages.push(message);
            }
            this.lastId = Math.max(this.lastId, parseInt(message.id));
        }
    }

    time(value) {
        return value ? luxon.DateTime.fromISO(value, { zone: "utc" }).toLocal().toFormat("dd LLL, HH:mm") : "";
    }

    size(bytes) {
        return bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
    }

    onScroll(ev) {
        const box = ev.target;
        this.stick = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
    }

    onKeydown(ev) {
        if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) {
            ev.preventDefault();
            this.send();
        }
    }

    pickFiles(ev) {
        const picked = Array.from(ev.target.files || []);
        ev.target.value = "";
        for (const file of picked) {
            const ending = file.name.split(".").pop().toLowerCase();
            if (this.state.files.length >= MAX_FILES) {
                this.state.error = _t("Up to 5 files in a message");
            } else if (!ENDINGS.includes(ending)) {
                this.state.error = _t("File type not allowed. Allowed: JPG, PNG, PDF, Word, Excel");
            } else if (file.size > MAX_BYTES) {
                this.state.error = _t("Each file up to 10 MB");
            } else {
                this.state.files.push(file);
                this.state.error = "";
            }
        }
    }

    removeFile(index) {
        this.state.files.splice(index, 1);
    }

    async send() {
        const text = this.state.text.trim();
        if (this.state.sending || (!text && !this.state.files.length)) {
            return;
        }
        this.state.sending = true;
        this.state.error = "";
        const body = new FormData();
        body.append("csrf_token", odoo.csrf_token);
        body.append("thread_id", this.threadId);
        body.append("text", text);
        body.append("client_uid", this.uid || (this.uid = `b${Date.now()}${Math.random().toString(36).slice(2, 8)}`));
        for (const file of this.state.files) {
            body.append("files", file);
        }
        try {
            const response = await fetch("/leaders/chat/backend/send", { method: "POST", body });
            const data = await response.json();
            if (response.ok) {
                this.add([data.message]);
                this.state.text = "";
                this.state.files = [];
                this.uid = null;
                this.stick = true;
                this.poll();
            } else {
                this.state.error = data.message || _t("The message was not sent. Try again.");
                this.poll();
            }
        } catch (error) {
            this.state.error = _t("The message was not sent. Try again.");  // the same id goes again: no double message
        } finally {
            this.state.sending = false;
        }
    }
}

registry.category("fields").add("leaders_chat", {
    component: LeadersChat,
    supportedTypes: ["integer"],
});
