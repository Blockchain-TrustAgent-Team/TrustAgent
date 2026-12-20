import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'
import services from './src/services.json'

const proxy = Object.fromEntries(services.map(({name, port}) => [
  '^/local-health/' + name + '$',
  { target: 'http://127.0.0.1:' + port, rewrite: () => '/health' }
]))

export default defineConfig({
  plugins: [vue()],
  envDir: '..',
  server: {
    host: '127.0.0.1', port: 5173, strictPort: true,
    proxy: { ...proxy, '/api': { target: 'http://127.0.0.1:8000', ws: true } }
  },
  preview: { host: '127.0.0.1', proxy: { ...proxy, '/api': { target: 'http://127.0.0.1:8000', ws: true } } }
})

