const {build, Platform, Arch} = require('electron-builder');
const {copyFileSync, mkdirSync, readFileSync, writeFileSync} = require('node:fs');
const path = require('node:path');

const source = __dirname;
const root = path.dirname(source);
const local = process.argv.includes('--local');
const mac = process.platform === 'darwin';
const win = process.platform === 'win32';
if (!mac && !win) throw new Error('Build on the target desktop operating system.');
const origin = new URL(local ? 'http://localhost:18076' : process.env.AGORA_DESKTOP_ORIGIN || '');
if (origin.href !== origin.origin + '/' || origin.username || origin.password ||
    (!local && (origin.protocol !== 'https:' || origin.hostname === 'localhost'))) {
    throw new Error('Set a permanent HTTPS origin for release builds.');
}
const appId = local ? 'com.agora.family.local' : process.env.AGORA_DESKTOP_APP_ID;
if (!/^(?:[A-Za-z][A-Za-z0-9-]*\.){2,}[A-Za-z][A-Za-z0-9-]*$/.test(appId || '')) {
    throw new Error('Set the organization’s release bundle identifier.');
}
let publish = null;
if (!local) {
    const feed = new URL(process.env.AGORA_DESKTOP_UPDATE_URL || '');
    if (feed.origin !== origin.origin || feed.username || feed.password || feed.search || feed.hash ||
        !feed.pathname.startsWith('/downloads/')) throw new Error('Use the release host’s HTTPS download directory for updates.');
    publish = {provider:'generic', url:feed.href};
    if (win && !process.env.AGORA_WINDOWS_PUBLISHER) throw new Error('Set the Windows certificate publisher.');
    if (mac && !((process.env.APPLE_API_KEY && process.env.APPLE_API_KEY_ID && process.env.APPLE_API_ISSUER)
        || (process.env.APPLE_ID && process.env.APPLE_APP_SPECIFIC_PASSWORD && process.env.APPLE_TEAM_ID)
        || process.env.APPLE_KEYCHAIN_PROFILE)) throw new Error('Configure Apple notarization credentials on the Mac.');
}
const channel = local ? 'local' : 'release';
const stage = path.join(root, '.local', 'native-desktop-' + channel);
const name = local ? 'Agora Local Test' : 'Agora';
mkdirSync(stage, {recursive:true});
for (const file of ['main.cjs','offline.html']) copyFileSync(path.join(source,file),path.join(stage,file));
copyFileSync(path.join(root,'web','agora-512.png'),path.join(stage,'agora.png'));
const pkg = JSON.parse(readFileSync(path.join(source,'package.json'), 'utf8'));
writeFileSync(path.join(stage,'package.json'), JSON.stringify({name:pkg.name,version:pkg.version,
    description:pkg.description,author:pkg.author,main:pkg.main}));
writeFileSync(path.join(stage,'release.json'), JSON.stringify({origin:origin.origin,channel,updateFeed:publish?.url}));
const config = {
    appId, productName:name, asar:true, forceCodeSigning:!local, npmRebuild:false,
    electronDist:path.join(source,'node_modules','electron','dist'),
    electronVersion:pkg.devDependencies.electron,
    directories:{app:stage,output:path.join(root,'artifacts','native-desktop',channel)},
    files:['main.cjs','offline.html','release.json','agora.png','package.json'],
    extraMetadata:{name:local ? 'agora-desktop-local' : 'agora-desktop'},
    ...(publish ? {publish:[publish]} : {}),
    win:{icon:path.join(root,'web','favicon.ico'), ...(local ? {} : {publisherName:process.env.AGORA_WINDOWS_PUBLISHER})},
    nsis:{oneClick:false,perMachine:false,allowToChangeInstallationDirectory:true,deleteAppDataOnUninstall:false},
    mac:{icon:path.join(stage,'agora.png'),category:'public.app-category.education',
        minimumSystemVersion:'14.0.0',
        hardenedRuntime:!local, identity:local ? null : undefined, notarize:!local,
        entitlements:path.join(source,'mac-entitlements.plist'), entitlementsInherit:path.join(source,'mac-entitlements.plist'),
        extendInfo:{NSMicrophoneUsageDescription:'Agora transcribes a family conversation after you start recording.'}},
};
if (!local) {
    config.extraResources = [{from:path.join(source,'node_modules'), to:'desktop-deps', filter:[
        'electron-updater/**','builder-util-runtime/**','fs-extra/**','graceful-fs/**','jsonfile/**',
        'universalify/**','js-yaml/**','argparse/**','lazy-val/**','lodash.escaperegexp/**','lodash.isequal/**',
        'semver/**','sax/**','debug/**','ms/**','tiny-typed-emitter/**',
    ]}];
}
const arch = process.arch === 'arm64' ? Arch.arm64 : Arch.x64;
const targets = (mac ? Platform.MAC : Platform.WINDOWS).createTarget(
    process.argv.includes('--dir') ? ['dir'] : mac ? ['dmg','zip'] : ['nsis'],arch);
build({config,targets,publish:'never'}).catch(error => {console.error(error.message); process.exitCode=1;});
