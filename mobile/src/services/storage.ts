import AsyncStorage from '@react-native-async-storage/async-storage'
import * as SecureStore from 'expo-secure-store'
import type { OfflineReviewItem, PairingConfig } from '../types'

const KEY_SERVER_URL = '@ars_memoriae:server_url'
const KEY_AUTH_TOKEN = 'ars_memoriae_auth_token'
const KEY_USER_EMAIL = '@ars_memoriae:user_email'
const KEY_OFFLINE_QUEUE = '@ars_memoriae:offline_queue'

// In-memory fallback if native storage is unavailable
const memoryStore = new Map<string, string>()

// Promise-chain mutex to serialize read-modify-write mutations on the offline queue
let queueMutex: Promise<void> = Promise.resolve()

function withQueueMutex<T>(fn: () => Promise<T>): Promise<T> {
  const next = queueMutex.then(fn, fn)
  queueMutex = next.then(
    () => undefined,
    () => undefined,
  )
  return next
}

async function getItem(key: string): Promise<string | null> {
  try {
    return await AsyncStorage.getItem(key)
  } catch {
    return memoryStore.get(key) ?? null
  }
}

async function setItem(key: string, value: string): Promise<void> {
  try {
    await AsyncStorage.setItem(key, value)
  } catch {
    memoryStore.set(key, value)
  }
}

async function removeItem(key: string): Promise<void> {
  try {
    await AsyncStorage.removeItem(key)
  } catch {
    memoryStore.delete(key)
  }
}

async function getSecret(key: string): Promise<string | null> {
  try {
    if (await SecureStore.isAvailableAsync()) {
      return await SecureStore.getItemAsync(key)
    }
  } catch {
    // Fall back on web / unsupported platforms
  }
  return getItem(key)
}

async function setSecret(key: string, value: string): Promise<void> {
  try {
    if (await SecureStore.isAvailableAsync()) {
      await SecureStore.setItemAsync(key, value)
      return
    }
  } catch {
    // Fall back on web / unsupported platforms
  }
  await setItem(key, value)
}

async function removeSecret(key: string): Promise<void> {
  try {
    if (await SecureStore.isAvailableAsync()) {
      await SecureStore.deleteItemAsync(key)
    }
  } catch {
    // Ignore secure store errors
  }
  await removeItem(key)
}

export const storage = {
  async getPairingConfig(): Promise<PairingConfig | null> {
    const server_url = await getItem(KEY_SERVER_URL)
    const token = await getSecret(KEY_AUTH_TOKEN)
    const email = await getItem(KEY_USER_EMAIL)
    if (!server_url || !token) return null
    return { server_url, token, email: email ?? undefined }
  },

  async savePairingConfig(config: PairingConfig): Promise<void> {
    await setItem(KEY_SERVER_URL, config.server_url.replace(/\/+$/, ''))
    await setSecret(KEY_AUTH_TOKEN, config.token)
    if (config.email) await setItem(KEY_USER_EMAIL, config.email)
  },

  async clearPairingConfig(): Promise<void> {
    await removeItem(KEY_SERVER_URL)
    await removeSecret(KEY_AUTH_TOKEN)
    await removeItem(KEY_USER_EMAIL)
  },

  async getOfflineQueue(): Promise<OfflineReviewItem[]> {
    const raw = await getItem(KEY_OFFLINE_QUEUE)
    if (!raw) return []
    try {
      return JSON.parse(raw) as OfflineReviewItem[]
    } catch {
      return []
    }
  },

  async enqueueOfflineReview(item: OfflineReviewItem): Promise<void> {
    await withQueueMutex(async () => {
      const queue = await this.getOfflineQueue()
      queue.push(item)
      await setItem(KEY_OFFLINE_QUEUE, JSON.stringify(queue))
    })
  },

  async removeOfflinePrefix(count: number): Promise<OfflineReviewItem[]> {
    return withQueueMutex(async () => {
      const queue = await this.getOfflineQueue()
      const remaining = queue.slice(Math.max(0, count))
      if (remaining.length === 0) {
        await removeItem(KEY_OFFLINE_QUEUE)
      } else {
        await setItem(KEY_OFFLINE_QUEUE, JSON.stringify(remaining))
      }
      return remaining
    })
  },

  async clearOfflineQueue(): Promise<void> {
    await withQueueMutex(async () => {
      await removeItem(KEY_OFFLINE_QUEUE)
    })
  },
}
