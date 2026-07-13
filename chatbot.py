from anthropic import Anthropic
from config import IDENTITY, TOOLS, MODEL, get_quote
from retriever import get_relevant_chunks
from dotenv import load_dotenv
import db

load_dotenv()


class ChatBot:
    def __init__(self, session_state):
        self.anthropic  = Anthropic()
        self.session_state = session_state

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _user_id(self):
        return getattr(self.session_state, "user_id", None)

    def _session_id(self):
        return getattr(self.session_state, "session_id", None)

    def _check_compression(self):
        """Called after every assistant turn. Triggers compression if threshold reached."""
        user_id = self._user_id()
        if not user_id:
            return
        self.session_state.turns_since_compression += 1
        if self.session_state.turns_since_compression >= db.COMPRESSION_THRESHOLD:
            offset      = self.session_state.compression_offset
            new_summary = db.compression_checkpoint(
                user_id,
                self._session_id(),
                self.session_state.messages[offset:],
                self.session_state.db_summary,
            )
            self.session_state.db_summary         = new_summary
            self.session_state.compression_offset = (
                len(self.session_state.messages) - db.COMPRESSION_KEEP_RAW
            )
            self.session_state.turns_since_compression = 0

    def _durability_checkpoint(self):
        """Write session state to DynamoDB before an irreversible action."""
        user_id = self._user_id()
        if not user_id:
            return
        offset = self.session_state.compression_offset
        db.durability_checkpoint(
            user_id,
            self._session_id(),
            self.session_state.db_summary,
            self.session_state.messages[offset:],
        )

    # ------------------------------------------------------------------
    # Claude API
    # ------------------------------------------------------------------

    def generate_message(self, messages, max_tokens):
        try:
            return self.anthropic.messages.create(
                model=MODEL,
                system=IDENTITY,
                max_tokens=max_tokens,
                messages=messages,
                tools=TOOLS,
            )
        except Exception as e:
            return {"error": str(e)}

    # ------------------------------------------------------------------
    # Main entry point
    # ------------------------------------------------------------------

    def process_user_input(self, user_input):
        retrieved = get_relevant_chunks(user_input)

        # Build api_messages before appending to history -- avoids the [:-1] pattern.
        # api_messages carries XML-wrapped retrieved context; session_state stores clean text.
        api_messages = self.session_state.messages + [
            {
                "role":    "user",
                "content": f"<retrieved_context>{retrieved}</retrieved_context>\n\n{user_input}",
            }
        ]
        self.session_state.messages.append({"role": "user", "content": user_input})

        # First call uses api_messages (RAG context injected). Subsequent calls in the
        # loop use session_state.messages (tool_use + tool_result already appended).
        messages = api_messages
        while True:
            response = self.generate_message(messages, max_tokens=2048)

            if isinstance(response, dict) and "error" in response:
                return f"An error occurred: {response['error']}"

            if response.stop_reason == "tool_use":
                tool_results = []
                for block in response.content:
                    if block.type == "tool_use":
                        result = self.handle_tool_use(block.name, block.input)
                        tool_results.append({
                            "type":        "tool_result",
                            "tool_use_id": block.id,
                            "content":     str(result),
                        })
                self.session_state.messages.append(
                    {"role": "assistant", "content": response.content}
                )
                self.session_state.messages.append(
                    {"role": "user", "content": tool_results}
                )
                messages = self.session_state.messages
            else:
                text_blocks = [b for b in response.content if hasattr(b, "text")]
                response_text = text_blocks[0].text if text_blocks else ""
                self.session_state.messages.append(
                    {"role": "assistant", "content": response_text}
                )
                self._check_compression()
                return response_text

    # ------------------------------------------------------------------
    # Tool dispatch
    # ------------------------------------------------------------------

    def handle_tool_use(self, func_name, func_params):
        if func_name == "get_quote":
            premium = get_quote(**func_params)
            return f"Quote generated: £{premium:.2f} per month"

        if func_name == "get_user_policies":
            policies = db.get_user_policies(self._user_id())
            if not policies:
                return "No active policies found for this customer."
            lines = []
            for p in policies:
                lines.append(
                    f"- {p.get('plan_name', p['plan_id'])} | "
                    f"policy_id: {p['policy_id']} | "
                    f"status: {p['status']} | "
                    f"premium: £{p.get('premium', '?')}/month | "
                    f"since: {p.get('start_date', '?')}"
                )
            return "\n".join(lines)

        if func_name == "place_order":
            self._durability_checkpoint()
            try:
                order = db.place_order(
                    self._user_id(),
                    self._session_id(),
                    func_params["plan_id"],
                    func_params.get("params", {}),
                )
                return (
                    f"Order placed. order_id: {order['order_id']} | "
                    f"plan: {order['plan_id']} | "
                    f"cooling-off expires: {order['cooling_off_expires_at'][:10]}"
                )
            except ValueError as e:
                return f"Order could not be placed: {e}"

        if func_name == "upgrade_policy":
            self._durability_checkpoint()
            try:
                updated = db.upgrade_policy(
                    self._user_id(),
                    self._session_id(),
                    func_params["policy_id"],
                    func_params["new_plan_id"],
                )
                return (
                    f"Policy upgraded. policy_id: {updated['policy_id']} | "
                    f"new plan: {updated['plan_id']} | "
                    f"new premium: £{updated.get('premium', '?')}/month"
                )
            except ValueError as e:
                return f"Upgrade could not be completed: {e}"

        if func_name == "cancel_order":
            try:
                updated = db.cancel_order(
                    self._user_id(),
                    self._session_id(),
                    func_params["order_id"],
                )
                return f"Order {updated['order_id']} has been cancelled."
            except ValueError as e:
                return f"Cancellation refused: {e}"

        if func_name == "remember_fact":
            db.remember_fact(self._user_id(), func_params["key"], func_params["value"])
            return "Noted."

        raise Exception(f"Unknown tool: {func_name}")
