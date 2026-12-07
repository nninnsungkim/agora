// Only a random change marker is shared between tabs. Account tokens stay in HttpOnly cookies.
const deviceChange = 'agora.account.device-change';
const sessionKeys = ['agora.local.gallery', 'agora.local.workbench', 'agora.feed.language-transfer', 'agora.account.workbench'];

function clearLocalAccess() {
    try { for (const name of sessionKeys) sessionStorage.removeItem(name); } catch {}
}
export function notifyAccountChange() {
    clearLocalAccess();
    try { localStorage.setItem(deviceChange, crypto.randomUUID()); } catch {}
}
export function watchAccountChanges() {
    function changed(event) {
        if (event.key !== deviceChange) return;
        clearLocalAccess();
        location.replace('/account' + (document.documentElement.lang === 'ko' ? '#ko' : ''));
    }
    function restored(event) {
        if (event.persisted) location.reload();
    }
    window.addEventListener('storage', changed);
    window.addEventListener('pageshow', restored);
    return () => {
        window.removeEventListener('storage', changed);
        window.removeEventListener('pageshow', restored);
    };
}
