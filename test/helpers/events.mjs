export function createTestEvents() {
  const clients = new Set();
  const connect = (conversationId, signal) => {
    let client;
    const body = new ReadableStream({
      start(controller) {
        client = { conversationId, controller, closed: false };
        clients.add(client);
        controller.enqueue(new TextEncoder().encode("event: ping\ndata: {}\n\n"));
        const close = () => {
          if (client.closed) return;
          client.closed = true;
          clients.delete(client);
          controller.close();
        };
        client.close = close;
        if (signal.aborted) close();
        else signal.addEventListener("abort", close, { once: true });
      },
      cancel() {
        if (client) {
          client.closed = true;
          clients.delete(client);
        }
      },
    });
    return Promise.resolve(new Response(body, {
      status: 200,
      headers: { "Content-Type": "text/event-stream; charset=utf-8" },
    }));
  };
  const publish = (conversationId, frame, close = false) => {
    let delivered = 0;
    for (const client of [...clients]) {
      if (client.conversationId !== conversationId || client.closed) continue;
      client.controller.enqueue(new TextEncoder().encode(frame));
      delivered++;
      if (close) client.close();
    }
    return { active_subscribers: clients.size, delivered };
  };
  return {
    connect,
    publishMessage(message) {
      return Promise.resolve(publish(
        message.meta.conversation_id,
        `data: ${JSON.stringify(message)}\n\n`,
      ));
    },
    publishDeletion(conversationId) {
      return Promise.resolve(publish(
        conversationId,
        "event: conversation_deleted\ndata: {}\n\n",
        true,
      ));
    },
  };
}
