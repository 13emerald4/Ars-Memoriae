import { mobileApi } from './api'
import { storage } from './storage'
import type { SyncEvent } from '../types'

export type SyncConnectionState = 'connecting' | 'connected' | 'disconnected'

type SyncListener = (event: SyncEvent) => void
type StateListener = (state: SyncConnectionState) => void

class MobileSyncService {
  private ws: WebSocket | null = null
  private pingInterval: ReturnType<typeof setInterval> | null = null
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null
  private connectionState: SyncConnectionState = 'disconnected'
  private syncListeners: Set<SyncListener> = new Set()
  private stateListeners: Set<StateListener> = new Set()
  private isDisposed = false

  public getState(): SyncConnectionState {
    return this.connectionState
  }

  public subscribe(listener: SyncListener): () => void {
    this.syncListeners.add(listener)
    return () => this.syncListeners.delete(listener)
  }

  public subscribeState(listener: StateListener): () => void {
    this.stateListeners.add(listener)
    listener(this.connectionState)
    return () => this.stateListeners.delete(listener)
  }

  private setState(state: SyncConnectionState) {
    if (this.connectionState !== state) {
      this.connectionState = state
      this.stateListeners.forEach((fn) => fn(state))
    }
  }

  private clearTimers() {
    if (this.pingInterval) {
      clearInterval(this.pingInterval)
      this.pingInterval = null
    }
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
  }

  public async start(): Promise<void> {
    this.isDisposed = false
    await this.connect()
  }

  public stop(): void {
    this.isDisposed = true
    this.clearTimers()
    if (this.ws) {
      const closing = this.ws
      this.ws = null
      closing.onclose = null
      try {
        closing.close()
      } catch {}
    }
    this.setState('disconnected')
  }

  private async connect(): Promise<void> {
    if (this.isDisposed) return
    this.clearTimers()

    const config = await storage.getPairingConfig()
    if (!config) {
      this.setState('disconnected')
      return
    }

    if (this.ws) {
      const stale = this.ws
      this.ws = null
      stale.onclose = null
      try {
        stale.close()
      } catch {}
    }

    this.setState('connecting')

    try {
      // Authenticate via first-frame AUTH message rather than URL query params.
      const wsUrl = `${config.server_url.replace(/^http/, 'ws')}/api/sync/ws`
      const socket = new WebSocket(wsUrl)
      this.ws = socket

      socket.onopen = () => {
        if (this.ws !== socket || this.isDisposed) return
        socket.send(JSON.stringify({ type: 'AUTH', token: config.token }))
        this.setState('connected')
        void this.flushOfflineQueue()

        this.pingInterval = setInterval(() => {
          if (this.ws === socket && socket.readyState === WebSocket.OPEN) {
            socket.send(JSON.stringify({ type: 'PING' }))
          }
        }, 20000)
      }

      socket.onmessage = (event) => {
        try {
          const parsed = JSON.parse(event.data) as SyncEvent
          this.syncListeners.forEach((fn) => fn(parsed))
        } catch (err) {
          console.debug('[Sync] Failed parsing event', err)
        }
      }

      socket.onclose = (event) => {
        if (this.ws === socket) this.ws = null
        this.clearTimers()
        this.setState('disconnected')
        // Do not retry rejected/expired tokens in a loop (WS policy violation 1008).
        if (!this.isDisposed && event?.code !== 1008) {
          this.reconnectTimer = setTimeout(() => {
            this.reconnectTimer = null
            void this.connect()
          }, 3500)
        }
      }

      socket.onerror = () => {
        try {
          socket.close()
        } catch {}
      }
    } catch {
      this.setState('disconnected')
      if (!this.isDisposed) {
        this.reconnectTimer = setTimeout(() => {
          this.reconnectTimer = null
          void this.connect()
        }, 5000)
      }
    }
  }

  public async flushOfflineQueue(): Promise<number> {
    const MAX_BATCH = 500
    let totalSynced = 0

    while (true) {
      const queue = await storage.getOfflineQueue()
      if (!queue.length) break
      const chunk = queue.slice(0, MAX_BATCH)
      try {
        const res = await mobileApi.batchSync(chunk)
        totalSynced += res.synced_count
        await storage.removeOfflinePrefix(chunk.length)
        if (chunk.length < MAX_BATCH) break
      } catch (err) {
        console.debug('[Sync] Offline queue flush deferred', err)
        break
      }
    }

    return totalSynced
  }
}

export const mobileSync = new MobileSyncService()
