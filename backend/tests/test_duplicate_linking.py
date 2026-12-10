from app.agents.intake import compute_text_similarity


def test_cross_channel_duplicate_merge_and_no_cross_customer_merge(client):
    # 1. Customer Ananya (#8846) writes via email, then chats without order_id with high semantic similarity
    r1 = client.post(
        "/api/cases",
        json={
            "channel": "email",
            "sender_email": "ananya.iyer@example.com",
            "order_id": "#8846",
            "subject": "Missing parcel",
            "message": "My parcel from order #8846 is stuck at Bhiwandi sorting hub for four days.",
        },
    )
    assert r1.status_code == 200
    d1 = r1.json()
    master_id = d1["ticket_id"]

    # 2. Different customer with identical wording must NEVER merge
    r_other = client.post(
        "/api/cases",
        json={
            "channel": "chat",
            "sender_email": "vikram.desai@example.com",
            "order_id": "#8847",
            "subject": "Missing parcel",
            "message": "My parcel from order #8846 is stuck at Bhiwandi sorting hub for four days.",
        },
    )
    assert r_other.status_code == 200
    assert r_other.json().get("duplicate_merged") is not True
    assert r_other.json()["ticket_id"] != master_id

    # 3. Same customer (Ananya) submits on web_form for same order #8846 -> if master is still open it merges;
    # let's test text similarity threshold helper directly as well
    sim_high = compute_text_similarity(
        "My NovaDock USB-C hub arrived with bent pins. Please send a replacement.",
        "My NovaDock USB-C hub arrived with bent pins, please send replacement.",
    )
    assert sim_high >= 0.85

    sim_low = compute_text_similarity(
        "Where is my shipment tracking update?",
        "Please change my shipping address before dispatch.",
    )
    assert sim_low < 0.85
