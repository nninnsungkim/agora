import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';

const unit = (path) => fileURLToPath(new URL(path, import.meta.url));

export default defineConfig(({ mode }) => {
    const live = mode === 'live-coach';
    const workbench = mode === 'workbench';
    const account = mode === 'account';
    const name = account ? 'account' : workbench ? 'workbench' : live ? 'live-coach' : 'companion';
    return {
        define: { 'process.env.NODE_ENV': JSON.stringify('production') },
        // The live workspace owns a shadow tree. Document-level token defaults
        // from SDS must attach to its host rather than the family-home page.
        css: live ? { postcss: { plugins: [{
            postcssPlugin: 'live-coach-theme-host',
            Rule(rule) {
                if (rule.selector.includes(':root')) {
                    rule.selector = rule.selector.replace(/:root\b/g, ':host');
                }
            },
        }] } } : undefined,
        build: {
            outDir: unit('../web/companion-dist'),
            emptyOutDir: false,
            // The Windows server exposes one named script for each surface.
            // Keep lazy component dependencies in that entry as well.
            rollupOptions: { output: { inlineDynamicImports: true } },
            lib: {
                entry: unit(account ? './src/account.jsx' : workbench ? './src/workbench.jsx' : live ? './src/live-coach/index.jsx' : './src/companion.js'),
                formats: ['es'],
                fileName: name,
                cssFileName: name,
            },
        },
    };
});
