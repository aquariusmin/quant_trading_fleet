import json
import asyncio
from fastapi import WebSocket
from typing import List
from core.logger import get_logger
from core.discord_notifier import notifier as discord_notifier

logger = get_logger("websocket_manager")

class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)
        logger.info(f"New WebSocket client connected. Total clients: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
            logger.info(f"WebSocket client disconnected. Total clients: {len(self.active_connections)}")

    async def send_personal_message(self, message: str, websocket: WebSocket):
        await websocket.send_text(message)

    async def broadcast(self, data: dict):
        """
        Broadcast JSON data to all active WebSocket connections.

        Also fans the event out to Discord (non-blocking). This is done before the
        early-return so alerts are delivered even when no browser is connected.
        """
        # Forward trade/bot-status events to Discord alerts.
        discord_notifier.dispatch_event(data)

        if not self.active_connections:
            return
            
        message = json.dumps(data)
        disconnected_sockets = []

        # Snapshot the list: connect()/disconnect() from other coroutines may
        # mutate active_connections across the awaits below.
        for connection in list(self.active_connections):
            try:
                await connection.send_text(message)
            except Exception as e:
                logger.error(f"Error sending message to client: {e}")
                disconnected_sockets.append(connection)
                
        # Clean up dead connections
        for dead_socket in disconnected_sockets:
            self.disconnect(dead_socket)

    @staticmethod
    def _log_task_exception(task: "asyncio.Task"):
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error(f"Broadcast task failed: {exc}")

    def broadcast_sync(self, data: dict):
        """
        Synchronous wrapper for broadcast to be used in non-async functions.
        """
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                task = loop.create_task(self.broadcast(data))
                # Without this, an exception raised inside broadcast() is only
                # surfaced as an "unretrieved task exception" warning at GC time.
                task.add_done_callback(self._log_task_exception)
            else:
                loop.run_until_complete(self.broadcast(data))
        except Exception as e:
            # Fallback if no loop is running in the current thread
            try:
                new_loop = asyncio.new_event_loop()
                new_loop.run_until_complete(self.broadcast(data))
                new_loop.close()
            except Exception as inner_e:
                logger.error(f"Failed to broadcast sync: {e}, {inner_e}")

manager = ConnectionManager()
