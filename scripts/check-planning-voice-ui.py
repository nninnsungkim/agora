"""Edge with two real local WebRTC peers, fake microphone and authored Realtime events."""
import json
from pathlib import Path
from time import monotonic, sleep

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
BASE = 'http://localhost:37892'
PAGE = '''<!doctype html><meta charset="utf-8"><button id="talk">Talk</button>
<script type="module" src="/scenario.js"></script>'''
SCENARIO = '''
import {createPlanningVoice} from '/voice.js';
const states = [], turns = [], commands = [];
let parentMic, remote, remoteChannel, disconnected = false;
const nativeMic = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
navigator.mediaDevices.getUserMedia = async options => {
  parentMic = await nativeMic(options);
  return parentMic;
};
const voice = createPlanningVoice({
  async connect({sdp}) {
    remote = new RTCPeerConnection();
    remote.ondatachannel = e => {
      remoteChannel = e.channel;
      remoteChannel.onmessage = e => commands.push(JSON.parse(e.data));
    };
    const fakeSpeaker = await nativeMic({audio:true});
    remote.addTrack(fakeSpeaker.getAudioTracks()[0], fakeSpeaker);
    await remote.setRemoteDescription({type:'offer',sdp});
    await remote.setLocalDescription(await remote.createAnswer());
    if (remote.iceGatheringState !== 'complete')
      await new Promise(resolve => remote.onicegatheringstatechange = () => {
        if (remote.iceGatheringState === 'complete') resolve();
      });
    return {call_id:'local-peer',sdp:remote.localDescription.sdp,max_seconds:40};
  },
  async disconnect({call_id}) { disconnected = call_id === 'local-peer'; remote.close(); },
  onTurn: row => { turns.push(row); },
  onState: state => { states.push(state); },
});
document.querySelector('button').onclick = () => voice.start();
window.inspect = () => ({states,turns,commands,disconnected,
  mic: parentMic?.getAudioTracks()[0]?.readyState, enabled:parentMic?.getAudioTracks()[0]?.enabled});
window.control = voice;
window.say = events => events.forEach(e => remoteChannel.send(JSON.stringify(e)));
'''


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True, args=[
            '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'])
        try:
            page = browser.new_page()
            routes = {'/smoke': ('text/html', PAGE), '/scenario.js': ('text/javascript', SCENARIO),
                      '/voice.js': ('text/javascript', (ROOT / 'companion-web/src/planning-voice.js').read_text())}

            def serve(route):
                entry = routes.get(route.request.url.removeprefix(BASE))
                if not entry:
                    return route.abort()
                route.fulfill(content_type=entry[0], body=entry[1], headers={
                    'Content-Security-Policy': "default-src 'self'; frame-ancestors 'none'; form-action 'self'"})

            page.route('**/*', serve)
            page.goto(BASE + '/smoke')
            page.locator('#talk').click()
            def wait_until(expression):
                deadline = monotonic() + 16
                while monotonic() <= deadline:
                    if page.evaluate(expression):
                        return
                    sleep(.05)
                raise AssertionError(page.evaluate('inspect()'))
            wait_until("window.inspect().commands.some(e => e.type === 'response.create')")
            page.evaluate('control.setMuted(true)')
            assert page.evaluate('inspect().enabled === false && inspect().states.at(-1).status === "muted"')
            page.evaluate('control.setMuted(false)')
            page.evaluate('''say([
                {type:'input_audio_buffer.committed',item_id:'one'},
                {type:'response.created',response:{id:'a'}},
                {type:'output_audio_buffer.started',response_id:'a'},
                {type:'response.output_audio_transcript.done',response_id:'a',item_id:'a1',transcript:'Use poster paper.'},
                {type:'input_audio_buffer.speech_started'},
                {type:'response.done',response:{id:'a',status:'cancelled'}},
                {type:'conversation.item.input_audio_transcription.completed',item_id:'one',transcript:'Ten minutes.'},
                {type:'input_audio_buffer.committed',item_id:'two'},
                {type:'conversation.item.input_audio_transcription.completed',item_id:'two',transcript:'No paper.'},
                {type:'response.output_audio_transcript.done',response_id:'b',item_id:'b1',transcript:'Would a quick vote work?'},
                {type:'response.done',response:{id:'b',status:'completed'}},
                {type:'output_audio_buffer.stopped',response_id:'b'}
            ])''')
            wait_until('inspect().turns.length === 3')
            assert page.evaluate('inspect().turns.map(t => t.text)') == [
                'Ten minutes.', 'No paper.', 'Would a quick vote work?']
            awaitable_stop = 'async () => { await control.stop(); return inspect(); }'
            result = page.evaluate(awaitable_stop)
            assert result['disconnected'] and result['mic'] == 'ended', result
            print(json.dumps(dict(browser='Edge', transport='local WebRTC', fake_microphone=True,
                open=True, mute=True, interrupted_answer_excluded=True, stopped=True, turns=len(result['turns']))))
        finally:
            browser.close()


if __name__ == '__main__':
    main()
