// Edge replay probe. Read layout after paint without scrolling, focusing or opening a card.
// Line extents catch clipping. Hit tests at three positions per line sample occlusion.
() => Array.from(document.querySelectorAll('#coaching .stack-point'), row => {
    const content = row.querySelector('.talking-point');
    const lead = row.querySelector('.talking-point-lead');
    function inspectText(element) {
        if (!element || !element.checkVisibility()) return 'hidden';
        const range = document.createRange();
        range.selectNodeContents(element);
        const lines = [...range.getClientRects()].filter(r => r.width && r.height);
        if (!lines.length) return 'hidden';
        let top = 0, left = 0, right = innerWidth, bottom = innerHeight;
        for (let ancestor = element; ancestor; ancestor = ancestor.assignedSlot ||
                ancestor.parentElement || ancestor.getRootNode()?.host) {
            const style = getComputedStyle(ancestor), box = ancestor.getBoundingClientRect();
            if (/(auto|scroll|clip|hidden)/.test(style.overflowY)) {
                top = Math.max(top, box.top + ancestor.clientTop);
                bottom = Math.min(bottom, box.top + ancestor.clientTop + ancestor.clientHeight);
            }
            if (/(auto|scroll|clip|hidden)/.test(style.overflowX)) {
                left = Math.max(left, box.left + ancestor.clientLeft);
                right = Math.min(right, box.left + ancestor.clientLeft + ancestor.clientWidth);
            }
        }
        if (lines.some(r => r.left < left || r.right > right || r.top < top || r.bottom > bottom))
            return 'clipped';
        for (const r of lines) {
            const y = (r.top + r.bottom) / 2;
            for (const x of [r.left + 1, (r.left + r.right) / 2, r.right - 1])
                if (!element.contains(document.elementFromPoint(x, y))) return 'occluded';
        }
        return 'visible';
    }
    const detail = [...row.querySelectorAll('.talking-point-detail')];
    const leadVisibility = inspectText(lead);
    const detailVisibility = detail.map(inspectText);
    const full = content.dataset.guidanceMessage.trim().replace(/\s+/g, ' ');
    const reproduced = [lead.textContent, ...detail.map(node => node.textContent)].join(' ')
        .trim().replace(/\s+/g, ' ') === full;
    return {
        display_id: content.dataset.displayId, slot_id: row.dataset.stackId,
        top_px: Number(lead.getBoundingClientRect().top.toFixed(2)),
        focused: row.contains(document.activeElement), lead_visibility: leadVisibility,
        disclosure_open: Boolean(row.querySelector('details')?.open),
        expanded_detail_top_px: detail.filter(node => node.checkVisibility())
            .map(node => Number(node.getBoundingClientRect().top.toFixed(2))),
        detail_visibility: detailVisibility, full_message_visible: reproduced &&
            leadVisibility === 'visible' && detailVisibility.every(status => status === 'visible')
    };
})
