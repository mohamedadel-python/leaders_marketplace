/** @odoo-module **/
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { chatPing } from "./chat_sound";

// the sound and the note when a chat message comes, on any screen of the back office
export const chatAlerts = {
    dependencies: ["bus_service", "notification", "action"],
    start(env, { bus_service, notification, action }) {
        bus_service.subscribe("leaders_chat/message", (payload) => {
            chatPing();
            if (window.lmChatOpen === payload.threadId) {
                return;  // it is on the screen of the person: the conversation shows it
            }
            notification.add(payload.text || "", {
                title: payload.name ? `${payload.title} - ${payload.name}` : payload.title,
                type: "info",
                buttons: [{
                    name: _t("Open"),
                    primary: true,
                    onClick: () => action.doAction(`leaders_marketplace.action_chat_${payload.type}`, {
                        props: { resId: payload.threadId }, viewType: "form",
                    }),
                }],
            });
        });
        bus_service.start();
    },
};

registry.category("services").add("leaders_chat_alerts", chatAlerts);
