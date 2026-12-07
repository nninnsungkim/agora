const {app, BrowserWindow, Menu, session, shell} = require('electron');
const {readFileSync} = require('node:fs');
const path = require('node:path');

const config = JSON.parse(readFileSync(path.join(__dirname, 'release.json'), 'utf8'));
const server = new URL(config.origin);
const local = config.channel === 'local' && server.origin === 'http://localhost:18076';
if (!local && server.protocol !== 'https:') throw new Error('Agora requires its HTTPS service.');
if (server.href !== server.origin + '/' || server.username || server.password) {
    throw new Error('Invalid Agora service address.');
}

function sameOrigin(value) {
    try { return new URL(value).origin === server.origin; } catch { return false; }
}

function allowedPermission(permission, origin, details) {
    if (!sameOrigin(origin) || details?.isMainFrame === false) return false;
    return permission === 'notifications' || permission === 'media' &&
        (details?.mediaType === 'audio' ||
         (details?.mediaTypes?.length === 1 && details.mediaTypes[0] === 'audio'));
}

const webPreferences = {
    contextIsolation: true, sandbox: true, nodeIntegration: false, webSecurity: true,
    navigateOnDragDrop: false, webviewTag: false,
};

function configure(window) {
    const contents = window.webContents;
    for (const event of ['will-navigate', 'will-redirect']) {
        contents.on(event, (navigation, url) => {
            if (!sameOrigin(navigation.url || url)) navigation.preventDefault();
        });
    }
    contents.on('will-attach-webview', event => event.preventDefault());
    contents.setWindowOpenHandler(({url}) => {
        if (sameOrigin(url)) return {action: 'allow', overrideBrowserWindowOptions: {webPreferences}};
        try {
            if (new URL(url).protocol === 'https:') void shell.openExternal(url).catch(() => {});
        } catch {}
        return {action: 'deny'};
    });
}

function open() {
    const window = new BrowserWindow({
        width: 1320, height: 860, minWidth: 360, minHeight: 480,
        title: 'Agora', backgroundColor: '#f8f7f4',
        icon: path.join(__dirname, 'agora.png'),
        webPreferences,
    });
    window.webContents.on('did-fail-load', (_event, code, _description, url, mainFrame) => {
        if (!mainFrame || code === -3 || !sameOrigin(url)) return;
        void window.loadFile(path.join(__dirname, 'offline.html'));
    });
    void window.loadURL(new URL('/account', server).href).catch(() => {});
}

if (!app.requestSingleInstanceLock()) {
    app.quit();
} else {
    app.on('browser-window-created', (_event, window) => configure(window));
    app.whenReady().then(() => {
        const desktop = session.defaultSession;
        desktop.setPermissionCheckHandler((_contents, permission, origin, details) =>
            allowedPermission(permission, origin, details));
        desktop.setPermissionRequestHandler((contents, permission, callback, details) =>
            callback(sameOrigin(contents.getURL()) &&
                allowedPermission(permission, details.requestingUrl, details)));
        Menu.setApplicationMenu(Menu.buildFromTemplate([
            ...(process.platform === 'darwin' ? [{role: 'appMenu'}] : []),
            {role: 'editMenu'},
            {label: 'View', submenu: [
                {label: 'Reload Agora', accelerator: 'CmdOrCtrl+R', click: (_item, win) => {
                    if (!win) return;
                    if (sameOrigin(win.webContents.getURL())) win.reload();
                    else void win.loadURL(new URL('/account', server).href).catch(() => {});
                }},
                {role: 'resetZoom'}, {role: 'zoomIn'}, {role: 'zoomOut'}, {role: 'togglefullscreen'},
            ]},
            {role: 'windowMenu'},
            {label: 'Help', submenu: [{label: 'Install or update Agora', click: (_item, win) => {
                if (win) void win.loadURL(new URL('/desktop', server).href).catch(() => {});
            }}]},
        ]));
        open();
        app.on('activate', () => { if (!BrowserWindow.getAllWindows().length) open(); });
        if (config.updateFeed) {
            const {autoUpdater} = require(path.join(process.resourcesPath,'desktop-deps','electron-updater'));
            autoUpdater.autoDownload = false;
            autoUpdater.autoInstallOnAppQuit = false;
            autoUpdater.on('error', () => {});
            // A signed installer remains available on the release site. The
            // app never restarts or replaces a live recording automatically.
            autoUpdater.on('update-available', () => {
                const windows = BrowserWindow.getAllWindows();
                if (windows.length) windows[0].setTitle('Agora · Update available');
            });
            void autoUpdater.checkForUpdates().catch(() => {});
        }
    });
    app.on('second-instance', () => {
        const window = BrowserWindow.getAllWindows()[0];
        if (window) {
            if (window.isMinimized()) window.restore();
            window.focus();
        }
    });
    app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
}
