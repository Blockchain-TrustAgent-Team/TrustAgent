import { createServer } from 'node:http'
import { resolve } from 'node:path'
import { config } from 'dotenv'

config({ path: resolve(__dirname, '../../../.env'), quiet: true })
const port = 3000

createServer((req, res) => {
  res.setHeader('Content-Type', 'application/json; charset=utf-8')
  if (req.method === 'GET' && req.url === '/health') {
    res.end(JSON.stringify({ service: 'blockchain-gateway', status: 'ok' }))
    return
  }
  res.writeHead(404)
  res.end(JSON.stringify({ code: 5004, message: 'Route not found', data: null }))
}).listen(port, '127.0.0.1', () => console.log('Gateway listening on', port))
