import assert from 'node:assert/strict';
import {test} from 'node:test';
import {dictateFeedRequest, localFeedRecognizer} from '../companion-web/src/feed-dictation.js';

test('browsing never starts a microphone, installs a pack or activates a remote recognizer', async () => {
    class Local {
        get processLocally() { return false; }
        static async available(options) {
            assert.deepEqual(options, {langs:['ko-KR'], processLocally:true});
            return 'downloadable';
        }
        constructor() { assert.fail('unexpected microphone construction'); }
    }
    for (const type of [undefined, class {}, Local]) assert.equal(await localFeedRecognizer(type,'ko-KR'), null);
});

test('local dictation accepts only a final turn and disconnects before reuse', async () => {
    let instance, heard = [], ended = 0;
    class Local {
        static async available() { return 'available'; }
        constructor() { instance = this; }
        get processLocally() { return this.local; }
        set processLocally(value) { this.local = value; }
        start() { assert.equal(this.processLocally,true); assert.equal(this.lang,'en-US'); }
        abort() { assert.equal(this.onresult,null); ended++; }
    }
    const type = await localFeedRecognizer(Local,'en-US');
    assert.equal(instance, undefined);
    const stop = dictateFeedRequest(type,'en-US', text => heard.push(text), () => {});
    instance.onresult({results:[{isFinal:false, 0:{transcript:'Compare'}}]});
    instance.onresult({results:[{isFinal:true, 0:{transcript:'Observe'}}]});
    assert.deepEqual(heard,['Observe']);
    stop();
    assert.equal(ended,1);
});
