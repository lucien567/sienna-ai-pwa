import { DatabaseSync } from "node:sqlite";
import { randomUUID } from "node:crypto";
import { mkdir, readFile, stat, unlink, writeFile } from "node:fs/promises";
import { basename, dirname, extname, join } from "node:path";


function attachmentUrls(rows) {
  return new Set(rows.flatMap(row => {
    try {
      const attachments = JSON.parse(row.attachments || "[]");
      return Array.isArray(attachments) ? attachments.map(item => item?.url).filter(Boolean) : [];
    } catch {
      return [];
    }
  }));
}

export function createTestStorage(path) {
  const uploadDir = join(dirname(path), "uploads");
  const db = new DatabaseSync(path);
  db.exec(`
    PRAGMA journal_mode = WAL;
    CREATE TABLE IF NOT EXISTS messages (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      conversation_id TEXT NOT NULL,
      sender_id TEXT NOT NULL,
      agent_id TEXT NOT NULL DEFAULT 'codex',
      role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
      text TEXT NOT NULL,
      attachments TEXT NOT NULL DEFAULT '[]',
      created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS messages_conversation_id_id ON messages (conversation_id, id);
    CREATE TABLE IF NOT EXISTS conversations (
      id TEXT PRIMARY KEY,
      codex_thread_id TEXT NOT NULL,
      memory_loaded INTEGER NOT NULL DEFAULT 0,
      agent_id TEXT NOT NULL DEFAULT 'codex',
      provider_id TEXT NOT NULL DEFAULT 'codex',
      title TEXT
    );
  `);
  const addColumn = (table, name, definition) => {
    if (!db.prepare(`PRAGMA table_info(${table})`).all().some(column => column.name === name)) {
      db.exec(`ALTER TABLE ${table} ADD COLUMN ${name} ${definition}`);
    }
  };
  addColumn("messages", "attachments", "TEXT NOT NULL DEFAULT '[]'");
  addColumn("messages", "agent_id", "TEXT NOT NULL DEFAULT 'codex'");
  addColumn("conversations", "memory_loaded", "INTEGER NOT NULL DEFAULT 0");
  addColumn("conversations", "agent_id", "TEXT NOT NULL DEFAULT 'codex'");
  addColumn("conversations", "provider_id", "TEXT NOT NULL DEFAULT 'codex'");
  addColumn("conversations", "title", "TEXT");
  db.exec(`
    INSERT INTO conversations (id, codex_thread_id, memory_loaded, agent_id, provider_id)
    SELECT DISTINCT messages.conversation_id, '', 0, 'codex', 'codex'
    FROM messages
    WHERE NOT EXISTS (SELECT 1 FROM conversations WHERE conversations.id = messages.conversation_id)
  `);

  const getConversation = db.prepare("SELECT codex_thread_id, memory_loaded, agent_id, provider_id, title FROM conversations WHERE id = ?");
  const getMessage = db.prepare("SELECT * FROM messages WHERE id = ?");
  return {
    listConversations: () => db.prepare(`
      SELECT conversations.id, conversations.agent_id, conversations.provider_id,
        COALESCE(conversations.title, (
          SELECT SUBSTR(REPLACE(REPLACE(messages.text, CHAR(13), ' '), CHAR(10), ' '), 1, 60)
          FROM messages WHERE messages.conversation_id = conversations.id AND messages.role = 'user'
          ORDER BY messages.id ASC LIMIT 1
        ), conversations.id) AS title,
        (SELECT messages.created_at FROM messages WHERE messages.conversation_id = conversations.id ORDER BY messages.id DESC LIMIT 1) AS last_message_at
      FROM conversations
      WHERE EXISTS (SELECT 1 FROM messages WHERE messages.conversation_id = conversations.id)
      ORDER BY last_message_at DESC, conversations.id ASC
    `).all(),
    getConversation: id => getConversation.get(id) || null,
    bindConversation: (id, agentId, providerId) => db.prepare(`
      INSERT INTO conversations (id, codex_thread_id, memory_loaded, agent_id, provider_id)
      VALUES (?, '', 0, ?, ?) ON CONFLICT(id) DO NOTHING
    `).run(id, agentId, providerId),
    renameConversation: (id, title) => db.prepare("UPDATE conversations SET title = ? WHERE id = ?").run(title, id),
    switchConversationProvider: (id, agentId, providerId) => db.prepare(`
      UPDATE conversations SET agent_id = ?, provider_id = ?, codex_thread_id = '', memory_loaded = 0 WHERE id = ?
    `).run(agentId, providerId, id),
    saveConversation: (id, threadId, agentId, providerId) => db.prepare(`
      INSERT INTO conversations (id, codex_thread_id, memory_loaded, agent_id, provider_id)
      VALUES (?, ?, 1, ?, ?)
      ON CONFLICT(id) DO UPDATE SET codex_thread_id = excluded.codex_thread_id,
        memory_loaded = 1, provider_id = excluded.provider_id
    `).run(id, threadId, agentId, providerId),
    history: (id, since, limit) => db.prepare(`
      SELECT * FROM messages WHERE conversation_id = ? AND id > ? ORDER BY id ASC LIMIT ?
    `).all(id, since, limit),
    historyBefore: (id, beforeId, limit) => db.prepare(`
      SELECT * FROM messages WHERE conversation_id = ? AND id < ? ORDER BY id ASC LIMIT ?
    `).all(id, beforeId, limit),
    saveMessage: (conversationId, senderId, agentId, role, text, attachments) => {
      const result = db.prepare(`
        INSERT INTO messages (conversation_id, sender_id, agent_id, role, text, attachments, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
      `).run(conversationId, senderId, agentId, role, text, JSON.stringify(attachments), new Date().toISOString());
      return getMessage.get(result.lastInsertRowid);
    },
    deleteConversation: async id => {
      const removed = attachmentUrls(db.prepare("SELECT attachments FROM messages WHERE conversation_id = ?").all(id));
      db.exec("BEGIN IMMEDIATE");
      try {
        db.prepare("DELETE FROM messages WHERE conversation_id = ?").run(id);
        db.prepare("DELETE FROM conversations WHERE id = ?").run(id);
        db.exec("COMMIT");
      } catch (error) {
        db.exec("ROLLBACK");
        throw error;
      }
      const retained = attachmentUrls(db.prepare("SELECT attachments FROM messages WHERE attachments != '[]'").all());
      for (const url of [...removed].filter(item => !retained.has(item))) {
        const storedName = url.match(/^\/relay\/uploads\/([a-f0-9-]+(?:\.[a-z0-9]{1,10})?)$/i)?.[1];
        if (storedName) await unlink(join(uploadDir, storedName)).catch(error => {
          if (error.code !== "ENOENT") throw error;
        });
      }
    },
    uploadAttachment: async (name, contentType, data) => {
      const originalName = basename(name).slice(0, 120);
      if (!originalName) throw new Error("name is required");
      const imageExtension = { "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp" }[contentType];
      const originalExtension = /^\.[a-z0-9]{1,10}$/i.test(extname(originalName)) ? extname(originalName).toLowerCase() : "";
      const storedName = `${randomUUID()}${imageExtension || ([".png", ".jpg", ".jpeg", ".webp"].includes(originalExtension) ? "" : originalExtension)}`;
      await mkdir(uploadDir, { recursive: true });
      await writeFile(join(uploadDir, storedName), data, { flag: "wx" });
      const extension = extname(storedName).toLowerCase();
      const mime = { ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".txt": "text/plain" }[extension] || "application/octet-stream";
      return { url: `/relay/uploads/${storedName}`, name: originalName, size: data.length, mime, kind: [".png", ".jpg", ".jpeg", ".webp"].includes(extension) ? "image" : "file" };
    },
    downloadAttachment: async storedName => {
      if (storedName !== basename(storedName) || !/^[a-f0-9-]+(?:\.[a-z0-9]{1,10})?$/i.test(storedName)) return null;
      const data = await readFile(join(uploadDir, storedName)).catch(error => {
        if (error.code === "ENOENT") return null;
        throw error;
      });
      if (!data) return null;
      const contentType = { ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".txt": "text/plain" }[extname(storedName).toLowerCase()] || "application/octet-stream";
      return { data, contentType };
    },
    resolveAttachments: async items => Promise.all(items.map(async item => {
      const storedName = item.url?.match(/^\/relay\/uploads\/([a-f0-9-]+(?:\.[a-z0-9]{1,10})?)$/i)?.[1];
      if (!storedName) throw new Error("invalid attachment");
      const path = join(uploadDir, storedName);
      const info = await stat(path);
      const extension = extname(storedName).toLowerCase();
      const mime = { ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".txt": "text/plain" }[extension] || "application/octet-stream";
      return { url: item.url, name: basename(item.name || "attachment").slice(0, 120), size: info.size, mime, kind: [".png", ".jpg", ".jpeg", ".webp"].includes(extension) ? "image" : "file", path };
    })),
    close: () => db.close(),
  };
}
