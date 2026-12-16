import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';

const target = process.env.VPAY_API_URL || 'http://127.0.0.1:8090';
const proxy = {
	'/api': {
		target,
		changeOrigin: true,
		rewrite: (p: string) => p.replace(/^\/api/, '')
	}
};

export default defineConfig({
	plugins: [sveltekit()],
	server: { host: '0.0.0.0', port: 5174, allowedHosts: true, proxy },
	preview: { host: '0.0.0.0', port: 5174, allowedHosts: true, proxy }
});
