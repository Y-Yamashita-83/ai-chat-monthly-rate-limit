"""Streamlit チャット UI。認証は ALB (Cognito) が行う。"""
import os

import httpx
import streamlit as st
from alb_auth import NotAuthenticated, get_user
from runtime_client import get_usage, invoke_runtime, new_session_id

REGION = os.environ.get("AWS_REGION", "ap-northeast-1")
RUNTIME_ARN = os.environ.get("RUNTIME_ARN", "")

st.set_page_config(page_title="AI チャット (月間トークン上限)")
st.title("AI チャット (月間トークン上限)")

try:
    user = get_user(st.context.headers)
except NotAuthenticated:
    st.error("認証情報を取得できません。ALB 経由でアクセスしてください。")
    st.stop()

token = user.token
st.sidebar.write("ユーザー")
st.sidebar.code(user.email or "(メールアドレスを取得できませんでした)")
st.sidebar.caption(f"sub: {user.sub}")
sidebar_usage = st.sidebar.empty()


def usage_text(usage: dict | None) -> str:
    if not usage:
        return "今月の使用量: (まだ取得していません)"
    return f"今月の使用量 ({usage['month']}): {usage['total']:,} / {usage['limit']:,} トークン"


def show_sidebar_usage() -> None:
    sidebar_usage.write(usage_text(st.session_state.get("usage")))


session_id = st.session_state.setdefault("sid", new_session_id())

# ログイン後 (セッション開始時) に 1 回だけ、今月の使用量を Runtime から取得する
if "usage_fetched" not in st.session_state:
    st.session_state["usage_fetched"] = True
    try:
        with st.sidebar:
            with st.spinner("今月の使用量を取得中..."):
                res = get_usage(region=REGION, runtime_arn=RUNTIME_ARN, token=token, session_id=session_id)
        if res.get("usage"):
            st.session_state["usage"] = res["usage"]
    except httpx.HTTPError:
        pass  # 取得できなくてもチャットは使える。次のチャットの応答で表示される

show_sidebar_usage()

history = st.session_state.setdefault("history", [])

for role, text in history:
    with st.chat_message(role):
        st.write(text)

if prompt := st.chat_input("メッセージを入力"):
    history.append(("user", prompt))
    with st.chat_message("user"):
        st.write(prompt)
    try:
        res = invoke_runtime(region=REGION, runtime_arn=RUNTIME_ARN, token=token, session_id=session_id, prompt=prompt)
    except httpx.HTTPStatusError as e:
        code = e.response.status_code
        st.error("ログインの有効期限切れの可能性があります。ページを再読み込みしてください。" if code in (401, 403) else f"Runtime エラー (HTTP {code})")
        st.stop()
    except httpx.HTTPError as e:
        st.error(f"Runtime 呼び出しに失敗しました: {type(e).__name__}")
        st.stop()

    usage = res.get("usage")
    if usage:
        st.session_state["usage"] = usage

    if res.get("ok"):
        history.append(("assistant", res["text"]))
        with st.chat_message("assistant"):
            st.write(res["text"])
            st.caption(usage_text(usage))
    elif res.get("error") == "quota_exceeded":
        st.error(f"今月の利用上限に達しました ({usage['total']:,} / {usage['limit']:,} トークン)。来月 1 日に再開します。")
    elif res.get("error") == "quota_unavailable":
        st.error("使用量を確認できないため利用できません。")
    else:
        st.error(f"エラーが発生しました: {res.get('error')}")

    show_sidebar_usage()
