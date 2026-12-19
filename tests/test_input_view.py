import json
import unittest

from astrbot_plugin_tavern.input_view import describe
from astrbot_plugin_tavern.inspection import Inspector
from astrbot_plugin_tavern.trace_store import TraceStore


def body(value, *extras):
    response = dict(name="soliumbra_reply", response={"content": json.dumps(value)})
    return dict(
        contents=[
            dict(
                role="user",
                parts=[
                    dict(functionResponse=response),
                    *extras,
                    dict(text='{"context":"sync"}'),
                ],
            )
        ]
    )


class InputTests(unittest.TestCase):
    def test_quote_mention(self):
        quote = dict(name="小雨", text="说好的排练呢？")
        value = dict(
            user_input="<attachment>", sender=dict(name="小雨"), quoted_messages=[quote]
        )
        at = dict(type="text", text="@夏目安安")
        shown = describe(body(value, at))
        self.assertEqual(
            shown,
            dict(
                question="@夏目安安",
                quotes=[quote],
                sender="小雨",
                media=0,
                steer=False,
            ),
        )
        projected = dict(
            contexts=[
                dict(role="tool", name="soliumbra_reply", content=json.dumps(value)),
                dict(role="user", content=[at]),
            ]
        )
        self.assertEqual(describe(projected), shown)
        self.assertEqual(describe(body(value))["question"], "")
        self.assertEqual(describe(body(value, dict(inlineData="hidden")))["media"], 1)

    def test_body_and_tool(self):
        value = dict(
            user_input="@夏目安安周日吧",
            quoted_messages=[dict(name="夏目安安", text="周几呢？")],
        )
        request = body(value)
        other = dict(user_input="工具中出现的同名字段")
        request["contents"].append(
            dict(
                role="user",
                parts=[
                    dict(
                        functionResponse=dict(
                            name="search", response={"content": json.dumps(other)}
                        )
                    )
                ],
            )
        )
        self.assertEqual(describe(request)["quotes"], value["quoted_messages"])
        self.assertEqual(describe(request)["question"], value["user_input"])
        self.assertFalse(
            describe(
                dict(
                    contexts=[
                        dict(role="tool", name="search", content=json.dumps(other))
                    ]
                )
            )
        )
        for literal in (
            "<attachment>",
            "原文\n\n<Quoted Message>\n(小雨): 内容\n</Quoted Message>",
            "@夏目安安",
        ):
            view = describe(body(dict(user_input=literal)))
            self.assertEqual(view["question"], literal)
            self.assertFalse(view["quotes"])

    def test_old_feed_and_steer(self):
        store = TraceStore()
        self.addCleanup(store.close)
        first = dict(
            user_input="<attachment>",
            sender=dict(name="小星"),
            quoted_messages=[dict(name="小星", text="排练？")],
        )
        follow = dict(
            user_input="周日见\n\n<Quoted Message>\n(夏目安安): 第一行\n第二行\n</Quoted Message>",
            sender=first["sender"],
            notices=["This is a steer for the current turn."],
        )
        for i, value in enumerate((first, follow, follow), 1):
            step = dict(
                turn_id="turn",
                detail_id=str(i),
                step=i,
                at=i,
                scope="demo",
                transport="普通",
                stats={"recent": min(i, 2)},
            )
            request = (
                body(first) if i == 1 else body(first, dict(text=json.dumps(value)))
            )
            store.save(step, dict(request=request, output=dict(calls=[])), initial=True)
        with store.db:
            store.db.execute("UPDATE conversations SET question='<attachment>'")
        before = store.get("1")
        row = store.feed()["turns"][0]
        self.assertEqual(row["question"], "")
        self.assertEqual(row["quotes"], first["quoted_messages"])
        self.assertEqual(len(row["followups"]), 1)
        extra = row["followups"][0]
        self.assertEqual(extra["sender"], "")
        self.assertEqual(extra["question"], "周日见")
        self.assertEqual(
            extra["quotes"], [dict(name="夏目安安", text="第一行\n第二行")]
        )
        inspector = Inspector()
        inspector.store.close()
        inspector.store = store
        timeline = inspector.detail("3")["timeline"]
        self.assertEqual(timeline[0]["quotes"], row["quotes"])
        self.assertEqual(timeline[1]["quotes"], extra["quotes"])
        self.assertNotIn("question", timeline[2])
        self.assertEqual(before, store.get("1"))
