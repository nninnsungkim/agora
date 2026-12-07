import {ui} from './pilot-text.mjs';

export async function preparePhoto(file, doc) {
    if (file.size > 15_000_000) throw new Error(ui('Choose a photo smaller than 15 MB.'));
    const bitmap = await createImageBitmap(file);
    try {
        const canvas = doc.createElement('canvas');
        const scale = Math.min(1, 1440 / Math.max(bitmap.width, bitmap.height));
        canvas.width = Math.max(1, Math.round(bitmap.width * scale));
        canvas.height = Math.max(1, Math.round(bitmap.height * scale));
        const context = canvas.getContext('2d', { alpha: false });
        context.fillStyle = 'white';
        context.fillRect(0, 0, canvas.width, canvas.height);
        context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        const original = canvas.toDataURL('image/jpeg', 0.85);
        if (original.length <= 800_000) return original;
        const smaller = canvas.toDataURL('image/jpeg', 0.65);
        if (smaller.length > 800_000) throw new Error(ui('That photo is too detailed. Try a closer crop of the materials.'));
        return smaller;
    } finally {
        bitmap.close();
    }
}
