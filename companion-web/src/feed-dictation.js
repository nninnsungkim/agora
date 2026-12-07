// This optional input only uses an already installed, local browser language pack.
export async function localFeedRecognizer(Recognition, language) {
    if (!Recognition?.available || !('processLocally' in Recognition.prototype)) return null;
    try {
        const status = await Recognition.available({langs:[language], processLocally:true});
        return status === 'available' ? Recognition : null;
    } catch { return null; }
}

export function dictateFeedRequest(Recognition, language, onText, onEnd) {
    const mic = new Recognition();
    mic.processLocally = true;
    if (mic.processLocally !== true) throw new Error('Local dictation unavailable');
    mic.lang = language;
    mic.continuous = false;
    mic.interimResults = false;
    mic.onresult = event => {
        const words = Array.from(event.results).filter(item => item.isFinal)
            .map(item => item[0]?.transcript?.trim()).filter(Boolean).join(' ');
        if (words) onText(words.slice(0,160));
    };
    mic.onerror = event => onEnd(event.error);
    mic.onend = () => onEnd();
    mic.start();
    return () => {
        mic.onresult = mic.onend = mic.onerror = null;
        mic.abort();
    };
}
