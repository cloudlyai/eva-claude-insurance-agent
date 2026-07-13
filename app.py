import streamlit as st
from chatbot import ChatBot
from config import TASK_SPECIFIC_INSTRUCTIONS
import db

# Demo users -- matches seed_dynamodb.py
DEMO_USERS = {
    "Alice Thompson": "user_001",
    "Bob Patel":      "user_002",
    "Carol Davies":   "user_003",
    "David Kim":      "user_004",
}


def _build_user_context(user: dict, prior_context: str) -> str:
    """Builds the <user_context> block injected alongside TASK_SPECIFIC_INSTRUCTIONS."""
    lines = [
        "<user_context>",
        f"Customer: {user.get('name', 'Unknown')}",
    ]
    facts = user.get("facts", {})
    if facts:
        lines.append("Known facts:")
        for k, v in facts.items():
            lines.append(f"  {k}: {v}")
    if prior_context:
        lines.append(f"Prior conversation summary:\n{prior_context}")
    lines.append("</user_context>")
    return "\n".join(lines)


def _init_user_session(user_id: str):
    """
    Called when a user is selected or changed in the sidebar.
    Calls db.get_or_create_session, builds messages, initialises compression tracking.
    """
    result       = db.get_or_create_session(user_id)
    user         = db.get_user(user_id)
    user_context = _build_user_context(user, result["prior_context"])

    # messages[0]: TASK_SPECIFIC_INSTRUCTIONS + user context block (never rendered in UI)
    st.session_state.messages = [
        {"role": "user", "content": TASK_SPECIFIC_INSTRUCTIONS + "\n\n" + user_context}
    ]

    # Restore conversation history
    if result["is_new"]:
        # Short prior session carried forward as raw messages (no compression happened)
        st.session_state.messages.extend(result["prior_messages"])
    else:
        # Resume: reload messages from last DynamoDB checkpoint
        st.session_state.messages.extend(result["current_messages"])

    # Compression tracking
    st.session_state.session_id              = result["session_id"]
    st.session_state.db_summary              = result["current_summary"]
    st.session_state.compression_offset      = 1  # index 0 is always-injected context, never compressed
    st.session_state.turns_since_compression = 0
    # render_offset marks where visible conversation starts in the UI.
    # Pre-loaded messages (resumed context or prior session carry-forward) are
    # model context only -- hidden from the user to avoid a "lost conversation" feeling.
    st.session_state.render_offset           = len(st.session_state.messages)


def main():
    st.title("Chat with Eva, Acme Insurance Company's Assistant")

    # ------------------------------------------------------------------
    # Sidebar -- user selector
    # ------------------------------------------------------------------
    with st.sidebar:
        st.header("Select Customer")
        options       = ["-- select --"] + list(DEMO_USERS.keys())
        selected_name = st.selectbox("Who are you?", options, key="name_selector")

        if selected_name != "-- select --":
            user_id = DEMO_USERS[selected_name]

            # Re-init only when the selection actually changes
            if st.session_state.get("user_id") != user_id:
                st.session_state.user_id = user_id
                _init_user_session(user_id)
                st.rerun()

            st.caption(f"user_id: {user_id}")

    # ------------------------------------------------------------------
    # Main chat area
    # ------------------------------------------------------------------
    if "user_id" not in st.session_state:
        st.info("Please select a customer from the sidebar to begin.")
        return

    chatbot = ChatBot(st.session_state)

    # Render history -- render_offset skips injected context and any pre-loaded
    # resume messages (those serve as model context, not UI history).
    for message in st.session_state.messages[st.session_state.render_offset:]:
        if isinstance(message["content"], str):
            with st.chat_message(message["role"]):
                st.markdown(message["content"])

    if user_msg := st.chat_input("Type your message here..."):
        st.chat_message("user").markdown(user_msg)

        with st.chat_message("assistant"):
            with st.spinner("Eva is thinking..."):
                response_placeholder = st.empty()
                full_response        = chatbot.process_user_input(user_msg)
                response_placeholder.markdown(full_response)


if __name__ == "__main__":
    main()
