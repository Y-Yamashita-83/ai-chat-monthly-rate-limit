from alert import build_message, send_alert


def test_message_100_percent_mentions_stop():
    subject, body = build_message(email="a@x", sub="s", month="2026-12", total=10050, limit=10000, percent=100)
    assert "100%" in subject and "a@x" in subject
    assert "10,050 / 10,000" in body and "停止" in body


def test_message_80_percent_does_not_mention_stop():
    _, body = build_message(email="a@x", sub="s", month="2026-12", total=8100, limit=10000, percent=80)
    assert "停止" not in body


def test_send_alert_publishes_with_email():
    class Cognito:
        def admin_get_user(self, UserPoolId, Username):
            return {"UserAttributes": [{"Name": "email", "Value": "user-a@example.com"}]}

    class Sns:
        def publish(self, **kw):
            self.kw = kw

    sns = Sns()
    send_alert(sns=sns, cognito=Cognito(), topic_arn="arn:t", user_pool_id="p", sub="s",
               month="2026-12", total=8100, limit=10000, percent=80)
    assert sns.kw["TopicArn"] == "arn:t" and "user-a@example.com" in sns.kw["Subject"]
