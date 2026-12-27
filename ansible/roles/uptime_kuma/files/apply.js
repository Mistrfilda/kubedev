// Runs in the pinned Kuma container. The only input with private values is stdin.
const { readFileSync } = require("node:fs");
const { io } = require("socket.io-client");

async function apply({ login, changes, ids }) {
    const socket = io("http://127.0.0.1:3001", { reconnection: false, transports: ["websocket"] });
    async function call(event, ...args) {
        const response = await socket.timeout(10000).emitWithAck(event, ...args);
        if (!response?.ok) throw new Error(event);
        return response;
    }

    try {
        // The socket connects before Kuma registers its request handlers.
        // Retry only this read-only readiness probe, never a login or mutation.
        let ready = false;
        for (let attempt = 0; attempt < 5 && !ready; attempt++) {
            try {
                ready = await socket.timeout(1000).emitWithAck("needSetup") === false;
            } catch {
                if (!socket.connected) break;
            }
        }
        if (!ready) throw new Error("Kuma is not initialized");
        await call("login", login);
        const notifications = new Map(Object.entries(ids.notifications));
        for (const { name, config, isDefault } of changes.notifications) {
            const saved = await call("addNotification", { ...config, name, isDefault, applyExisting: false },
                notifications.get(name) ?? null);
            notifications.set(name, saved.id);
        }

        const monitors = new Map(Object.entries(ids.monitors));
        const wasActive = new Map(Object.entries(ids.active));
        const resume = [];
        const pending = changes.monitors.slice();
        while (pending.length) {
            const next = pending.findIndex(m => !m.parent || monitors.has(m.parent));
            if (next < 0) throw new Error("Unresolved parent");
            const [desired] = pending.splice(next, 1);
            const { name, parent, notifications: channels, active, ...fields } = desired;
            const id = monitors.get(name);
            const previous = id ? (await call("getMonitor", id)).monitor : null;
            if (id && (previous.name !== name || previous.type !== fields.type ||
                (fields.type === "push" && previous.pushToken !== fields.pushToken))) {
                throw new Error("Monitor changed");
            }
            const monitor = {
                conditions: [], accepted_statuscodes: ["200-299"], maxretries: 0, resendInterval: 0,
                timeout: 48, ...previous, ...fields, name, parent: parent ? monitors.get(parent) : null,
                notificationIDList: Object.fromEntries(channels.map(channel => [notifications.get(channel), true])),
            };
            if (id) {
                if (wasActive.get(name) && !active) await call("pauseMonitor", id);
                // editMonitor expects a complete object, including non-managed settings.
                await call("editMonitor", monitor);
            } else {
                const created = await call("add", { ...monitor, active: false });
                monitors.set(name, created.monitorID);
            }
            if (active && !wasActive.get(name)) resume.push(monitors.get(name));
        }

        const pages = new Map(Object.entries(ids.pages));
        for (const { groups, ...page } of changes.pages) {
            if (!pages.has(page.slug)) await call("addStatusPage", page.title, page.slug);
            const previous = new Map(Object.entries(pages.get(page.slug) || {}));
            const links = groups.map(group => ({
                id: previous.get(group.name), name: group.name,
                monitorList: group.monitors.map(({ name, ...options }) => ({ id: monitors.get(name), ...options })),
            }));
            await call("saveStatusPage", page.slug, page, page.icon, links);
        }
        for (const id of resume) await call("resumeMonitor", id);
    } finally {
        socket.disconnect();
    }
}

apply(JSON.parse(readFileSync(0, "utf8"))).then(
    () => process.stdout.write('{"ok":true}'),
    () => process.stdout.write('{"ok":false}'),
);
