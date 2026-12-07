// Display formatting only. The original turn remains the coaching evidence.
const hesitation = /(?<![\p{L}\p{N}_'’\-])u(?:m+|h+)(?![\p{L}\p{N}_'’\-])[.,;:!?…]*/giu;
const quotedHesitation = /["'“‘`]\s*u(?:m+|h+)[\s.,;:!?…]*["'”’`]/iu;
const discussedHesitation = /\b(?:word|term|spelling|filler|hesitation|say|says|said|saying|pronounce)\s+u(?:m+|h+)\b|\bu(?:m+|h+)\s+(?:is|was|means?|spells?|sounds?)\b/iu;

export function readableTranscript(text) {
  // Quoted or explicitly discussed words can carry the point of the exchange.
  if (quotedHesitation.test(text) || discussedHesitation.test(text)) return text;
  let removed = false;
  const cleaned = text.replace(hesitation, (match, offset) => {
    const word = match.match(/^\p{L}+/u)[0];
    // Preserve acronyms, names within a sentence, and a written unit after a number.
    if (word === word.toUpperCase() ||
        (word[0] !== word[0].toLowerCase() && text.slice(0, offset).trim()) ||
        /\d\s*$/.test(text.slice(0, offset))) return match;
    removed = true;
    return '';
  });
  if (!removed) return text;
  return cleaned.replace(/[ \t]{2,}/g, ' ').trim();
}
// Partial diarization must not become a confident label on the entire sentence.
export function transcriptParts(turn) {
  const voice=turn.speaker_id?.match(/:speaker:(\d+)$/)?.[1];
  if(voice!==undefined)return [{text:turn.text,speaker:Number(voice)}];
  const spans=turn.speaker_spans||[];
  if(spans.map(s=>s.text).join('')!==turn.text)return [{text:turn.text,speaker:null}];
  return spans.map(s=>({text:s.text,speaker:Number.isInteger(s.speaker)&&s.speaker>=0?s.speaker:null}));
}

