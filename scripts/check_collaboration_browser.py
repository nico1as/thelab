"""Real browser, controller, storage and SSE; no model calls or production changes."""

import asyncio
import json
import socket
import tempfile
from pathlib import Path

import httpx
import uvicorn
from playwright.async_api import async_playwright, expect

from the_lab.api import create_app
from the_lab.channels import pair_channel
from the_lab.config import Settings
from the_lab.store import uid


async def main():
    with tempfile.TemporaryDirectory(prefix="lab-collaboration-ui-") as root:
        app = create_app(Settings(data_dir=Path(root)))
        runtime = app.state.runtime
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        base = f"http://127.0.0.1:{port}"
        try:
            async with httpx.AsyncClient(base_url=base, timeout=10) as client:
                for _ in range(100):
                    if server.started:
                        break
                    await asyncio.sleep(0.05)
                assert server.started
                response = await client.post("/api/projects", json={"name": "Conversation acceptance"})
                response.raise_for_status()
                project = response.json()
                pid = project["id"]
                (await client.post(f"/api/projects/{pid}/pause")).raise_for_status()
                response = await client.post(
                    f"/api/projects/{pid}/agents",
                    json={"name": "Peer", "task": "Inspect the shared data"},
                )
                response.raise_for_status()
                peer = response.json()["id"]
                runtime.message(pid, peer, "Private exchange retained", channel=peer, dispatch=False)
                for number in range(205):
                    runtime.message(pid, "human", f"Room history {number}", dispatch=False)

                errors = []
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(
                        executable_path="/usr/bin/google-chrome", args=["--no-sandbox"]
                    )
                    page = await browser.new_page(viewport={"width": 1400, "height": 950})
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    await page.goto(base)
                    await expect(page.locator("#messages")).to_contain_text("Room history 204")
                    await page.locator(f'#team [data-agent="{peer}"]').click()
                    await expect(page.locator("#messages")).to_contain_text("Private exchange retained")
                    await expect(page.locator("#messages")).not_to_contain_text("Room history")
                    runtime.store.patch(peer, reply_channel=peer)
                    await runtime.tool(peer, "ask_human", {
                        "question": "Which private sample should I inspect?",
                        "blocking": False,
                    }, uid())
                    await expect(page.locator("#question-strip")).to_contain_text("Which private sample")

                    # An intention must be visible before a final answer exists and
                    # remain in the individual conversation when the room is busy.
                    runtime.message(
                        pid, peer, "Inspect the data format first", channel=peer,
                        kind="update", dispatch=False,
                    )
                    toggle = page.locator(f'#messages [data-notes-agent="{peer}"] [data-working-notes]')
                    await expect(toggle).to_be_visible()
                    await toggle.click()
                    await expect(page.locator("#messages .working-notes-content")).to_contain_text("Inspect the data format first")
                    runtime.message(pid, peer, "The data format is documented", channel=peer, dispatch=False)
                    await expect(page.locator("#messages")).to_contain_text("The data format is documented")
                    await expect(toggle).to_have_count(1)
                    await page.locator("#toggle-working-notes").click()
                    await expect(page.locator("#messages .working-notes-content")).to_be_visible()

                    pair = pair_channel(project['director'], peer)
                    runtime.message(pid, project['director'], 'Private discussion between colleagues',
                                    channel=pair, dispatch=False)
                    await page.locator(f'#private-chats [data-chat-channel="{pair}"]').click()
                    await expect(page.locator('#messages')).to_contain_text('Private discussion between colleagues')
                    await expect(page.locator('#messages')).not_to_contain_text('Private exchange retained')
                    await expect(page.locator('#room-title')).to_contain_text('Peer')
                    await expect(page.locator('#routing-hint')).to_have_text('Private message to Peer only')
                    await expect(page.locator('#messages [data-message-reply]')).to_have_count(0)
                    await page.locator('#message').fill('Private instruction for Peer only, mentioning @Director')
                    await page.locator('#send').click()
                    await expect(page.locator('#messages')).to_contain_text('Private instruction for Peer only')
                    pair_messages = runtime.store.chat_messages(pid, channel=pair)
                    assert len(pair_messages) == 1  # Reading the exchange must not publish into it.
                    sent = runtime.store.chat_messages(pid, channel=peer)[-1]
                    assert sent['targets'] == [peer] and sent['channel'] == peer
                    assert sent['id'] not in {m['id'] for m in runtime.store.inbox(project['director'])}
                    await page.locator(f'#private-chats [data-chat-channel="{peer}"]').click()
                    await expect(page.locator('#messages')).to_contain_text('Private exchange retained')
                    await expect(page.locator('#messages')).not_to_contain_text('Private discussion between colleagues')

                    # The same viewed exchange, opened from the other agent, addresses only that agent.
                    await page.locator(f'#team [data-agent="{project["director"]}"]').click()
                    await page.locator(f'#private-chats [data-chat-channel="{pair}"]').click()
                    await expect(page.locator('#routing-hint')).to_have_text('Private message to Director only')
                    await page.locator('#message').fill('Private instruction for Director only')
                    await page.locator('#send').click()
                    await expect(page.locator('#messages')).to_contain_text('Private instruction for Director only')
                    sent = runtime.store.chat_messages(pid, channel=project['director'])[-1]
                    assert sent['targets'] == [project['director']]
                    assert sent['id'] not in {m['id'] for m in runtime.store.inbox(peer)}
                    assert len(runtime.store.chat_messages(pid, channel=pair)) == 1

                    await page.locator("#back-room").click()
                    await expect(page.locator("#messages")).to_contain_text("Room history 204")
                    await expect(page.locator("#messages")).not_to_contain_text("Inspect the data format first")
                    await expect(page.locator("#question-strip")).not_to_contain_text("Which private sample")
                    await expect(page.locator("#messages")).not_to_contain_text("Which private sample")

                    progress_ids = runtime.publish_communication(runtime.store.get(peer), {
                        'channel': 'room', 'natural_speech': 'Reading the checker for the human',
                        'strategy': 'Inspect the interface before using it', 'share': [],
                    })
                    progress_row = page.locator(f'#messages [data-notes-agent="{peer}"]')
                    await expect(progress_row).to_contain_text('Inspect the interface before using it')
                    await expect(page.locator(f'#messages [data-message-id="{progress_ids[1]}"]')).to_contain_text('Reading the checker for the human')
                    request = runtime.message(pid, project['director'], 'Please confirm the interface',
                                              targets=[peer], delivery='request')
                    await expect(page.locator(f'[data-message-id="{request["id"]}"]')).to_contain_text('To Peer')
                    info = runtime.message(pid, project['director'], 'Evidence for your records',
                                           targets=[peer], delivery='inform')
                    await expect(page.locator(f'[data-message-id="{info["id"]}"]')).to_contain_text('To Peer')

                    # Mentions work at the caret, not only at the end of a draft;
                    # keyboard completion must not submit the incomplete message.
                    await page.locator("#message").fill("Question @Pe about data")
                    await page.locator("#message").evaluate(
                        "el => { el.setSelectionRange(12, 12); el.dispatchEvent(new Event('input', {bubbles: true})); }"
                    )
                    await expect(page.locator('#mentions [data-mention="Peer"]')).to_be_visible()
                    await page.locator("#message").press("Enter")
                    await expect(page.locator("#message")).to_have_value("Question @Peer about data")
                    await page.locator("#send").click()
                    await expect(page.locator("#messages")).to_contain_text("Question @Peer about data")
                    conversation = (await client.get(f"/api/projects/{pid}/conversation")).json()
                    sent = next(m for m in conversation["messages"] if m["text"] == "Question @Peer about data")
                    assert sent["targets"] == [peer], sent

                    await page.locator("#message").fill("@al")
                    await expect(page.locator('#mentions [data-mention="all"]')).to_be_visible()
                    await page.locator("#message").press("Tab")
                    await expect(page.locator("#message")).to_have_value("@all ")

                    # Submit twice in the same event-loop turn, then keep typing.
                    # The real request is allowed to finish; no responses are mocked.
                    disabled = await page.evaluate("""() => {
                        const field = document.querySelector('#message');
                        const form = document.querySelector('#composer');
                        field.value = 'One message despite repeated submit';
                        form.requestSubmit();
                        form.requestSubmit();
                        field.value = 'My next draft stays here';
                        render();
                        return document.querySelector('#send').disabled;
                    }""")
                    assert disabled
                    await expect(page.locator("#messages")).to_contain_text("One message despite repeated submit")
                    await expect(page.locator("#send")).to_be_enabled()
                    await expect(page.locator("#message")).to_have_value("My next draft stays here")
                    conversation = (await client.get(f"/api/projects/{pid}/conversation")).json()
                    assert sum(m["text"] == "One message despite repeated submit" for m in conversation["messages"]) == 1

                    # Delay one genuine snapshot (not its contents), switch away
                    # and back, then release it after a newer snapshot is visible.
                    held, release, delivered = asyncio.Event(), asyncio.Event(), asyncio.Event()
                    route_pattern = f"**/api/projects/{pid}?channel=room"

                    async def delay_first_snapshot(route):
                        if held.is_set():
                            await route.continue_()
                            return
                        response = await route.fetch()
                        held.set()
                        await release.wait()
                        await route.fulfill(response=response)
                        delivered.set()

                    await page.route(route_pattern, delay_first_snapshot)
                    await page.evaluate("void refresh()")
                    await asyncio.wait_for(held.wait(), 10)
                    runtime.message(pid, "human", "The newest room snapshot wins", dispatch=False)
                    await page.locator(f'#team [data-agent="{peer}"]').click()
                    await expect(page.locator("#messages")).to_contain_text("Private exchange retained")
                    await page.locator("#back-room").click()
                    await expect(page.locator("#messages")).to_contain_text("The newest room snapshot wins")
                    release.set()
                    await asyncio.wait_for(delivered.wait(), 10)
                    await page.wait_for_timeout(150)
                    await expect(page.locator("#messages")).to_contain_text("The newest room snapshot wins")
                    await page.unroute(route_pattern, delay_first_snapshot)

                    result = await runtime.tool(peer, 'ask_human', {
                        'question': 'Context is full; history preserved.', 'options': [], 'blocking': True,
                        'channel': 'room',
                    }, uid())
                    runtime.store.patch(result['question_id'], kind='context')
                    runtime.store.patch(peer, context_usage={'input_tokens':102390, 'input_limit':64512,
                                                            'output_reserve':65536})
                    await page.evaluate('void refresh()')
                    await expect(page.locator('#question-strip')).to_contain_text('Peer needs context capacity')
                    await page.locator('[data-action="context-settings"]').click()
                    await expect(page.locator('#inference-form [name="context_window_tokens"]')).to_be_focused()
                    await page.locator('#settings-dialog [data-close]').click()
                    # Stop automatic scheduling for this transport-only acceptance.
                    runtime.closing = True
                    runtime.store.patch(pid, paused=False)
                    await page.locator('[data-agent-action="retry_context"]').click()
                    await expect(page.locator('#question-strip')).not_to_contain_text('needs context capacity')
                    assert runtime.store.get(result['question_id'])['status'] == 'answered'

                    await page.set_viewport_size({"width": 390, "height": 844})
                    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    await browser.close()
                    assert not errors, errors
                    print(json.dumps({
                        "direct_history_survives_busy_room": True,
                        "live_working_notes_and_private_scope": True,
                        "working_notes_and_explicit_recipient_labels": True,
                        "private_agent_exchanges_readable_human_messages_target_only_selected_agent": True,
                        "caret_mentions_and_keyboard_completion": True,
                        "single_send_and_preserved_draft": True,
                        "older_snapshot_cannot_overwrite_new_channel_view": True,
                        "mobile": True,
                        "context_settings_focus_and_explicit_retry": True,
                        "page_errors": errors,
                    }))
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 15)
            sock.close()


if __name__ == "__main__":
    asyncio.run(main())
