"""Meraki Business Analysis — Streamlit dashboard.

Run:  streamlit run dashboard/app.py
Data source: PostgreSQL 16 materialized views via SQLAlchemy 2.0 Core.
"""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from dashboard import queries as q

st.set_page_config(page_title="Meraki Business Analysis",
                   page_icon="📡", layout="wide")

STATUS_COLORS = {"online": "#2ca02c", "offline": "#d62728", "unknown": "#7f7f7f"}


# ----------------------------------------------------------------- sidebar
with st.sidebar:
    st.title("📡 Meraki Analytics")
    try:
        opts = q.filter_options()
    except Exception as exc:                            # DB not up yet
        st.error(f"Cannot reach PostgreSQL: {exc}")
        st.info("Start the stack with `docker compose up -d` and run the ETL.")
        st.stop()

    org_names = dict(zip(opts["orgs"]["org_id"], opts["orgs"]["name"]))
    sel_org_name = st.selectbox("Organization",
                                ["All organizations"] + list(org_names.values()))
    org_id = None
    if sel_org_name != "All organizations":
        org_id = next(k for k, v in org_names.items() if v == sel_org_name)

    nets = opts["networks"]
    if org_id:
        nets = nets[nets["org_id"] == org_id]
    sel_nets = st.multiselect("Networks", nets["name"].tolist())
    network_ids = (nets[nets["name"].isin(sel_nets)]["network_id"].tolist()
                   if sel_nets else None)

    days = st.slider("History window (days)", 7, 90, 30, step=7)
    model_filter = st.multiselect("Device models", opts["models"])

    st.divider()
    if st.button("🔄 Refresh data from cache"):
        st.cache_data.clear()
        st.rerun()

    last = q.last_sync()
    if not last.empty:
        r = last.iloc[0]
        st.caption(f"Last sync · {str(r['started_at'])[:16]} · {r['status']}")


# -------------------------------------------------------------------- main
st.header("Executive overview")
k = q.kpis(org_id).iloc[0]
c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Networks", int(k["networks"]))
c2.metric("Devices", int(k["devices"]))
c3.metric("Online", int(k["devices_online"]), f"{float(k['online_pct']):.1f}%")
c4.metric("Unique clients (24 h)", int(k["unique_clients"]))
c5.metric("Alerts (7 d)", int(k["alerts_7d"]))

health = q.device_health(org_id, network_ids)
if model_filter:
    health = health[health["model"].isin(model_filter)]

trend = q.daily_trend(org_id, network_ids, days=days)
clients = q.client_stats(org_id, network_ids)
devices = q.device_map(org_id, network_ids)
alerts = q.recent_alerts(org_id)

tab1, tab2, tab3, tab4, tab5 = st.tabs(
    ["📈 Usage & Clients", "🖥 Device Health", "👥 Client Analytics",
     "🗺 Locations", "🚨 Alerts"])

# -------------------------------------------------------------- usage tab
with tab1:
    if trend.empty:
        st.warning("No usage samples yet — run the ETL first.")
    else:
        agg = (trend.groupby("bucket", as_index=False)[["total_gb", "active_clients"]]
               .sum(numeric_only=True))
        col_a, col_b = st.columns([2, 1])
        with col_a:
            fig = go.Figure()
            fig.add_bar(x=agg["bucket"], y=agg["total_gb"], name="Daily GB",
                        marker_color="#1f77b4", opacity=.6)
            fig.add_scatter(x=agg["bucket"], y=agg["avg7"] if "avg7" in agg else
                            agg["total_gb"].rolling(7, min_periods=1).mean(),
                            name="7-day avg", line=dict(color="#ff7f0e", width=3))
            fig.update_layout(title=f"Network traffic — last {days} days",
                              yaxis_title="GB", height=420,
                              legend=dict(orientation="h"))
            st.plotly_chart(fig, use_container_width=True)
        with col_b:
            fig2 = px.area(agg, x="bucket", y="active_clients",
                           title="Active clients / day")
            fig2.update_layout(height=420, yaxis_title="clients")
            st.plotly_chart(fig2, use_container_width=True)

        by_net = (trend.groupby("network_name", as_index=False)["total_gb"]
                  .sum().sort_values("total_gb", ascending=False))
        st.plotly_chart(px.bar(by_net, x="total_gb", y="network_name",
                               orientation="h", title="Total GB per network",
                               color="total_gb", color_continuous_scale="Blues"),
                        use_container_width=True)

        pct = trend.dropna(subset=["pct_change_prev_day"])
        if not pct.empty:
            st.plotly_chart(
                px.line(pct, x="bucket", y="pct_change_prev_day",
                        color="network_name", markers=True,
                        title="Day-over-day traffic change (%)"),
                use_container_width=True)

# ------------------------------------------------------------ devices tab
with tab2:
    a, b = st.columns([3, 2])
    with a:
        hv = (health.groupby(["network_name", "status_col" if False else "model"],
                             as_index=False)[["total_devices", "online_devices",
                                              "offline_devices"]].sum())
        stacked = hv.melt(id_vars=["network_name", "model"],
                          value_vars=["online_devices", "offline_devices"],
                          var_name="state", value_name="count")
        stacked["state"] = stacked["state"].str.replace("_devices", "")
        st.plotly_chart(px.bar(stacked, x="network_name", y="count",
                               color="state", color_discrete_map=STATUS_COLORS,
                               title="Fleet status by network & model",
                               barmode="stack"),
                        use_container_width=True)
    with b:
        worst = (health.groupby("network_name", as_index=False)[["total_devices", "offline_devices"]]
                 .sum().assign(offline_share=lambda d: d.offline_devices / d.total_devices)
                 .sort_values("offline_share", ascending=False).head(8))
        st.plotly_chart(px.bar(worst, x="offline_share", y="network_name",
                               orientation="h", text_auto=".0%",
                               title="Most offline-prone networks",
                               color="offline_share",
                               color_continuous_scale="Reds"),
                        use_container_width=True)

    st.dataframe(
        health[["org_name", "network_name", "model", "total_devices",
                "online_devices", "offline_devices", "online_pct",
                "health_rank"]].sort_values("health_rank"),
        use_container_width=True, hide_index=True)

# ------------------------------------------------------------ clients tab
with tab3:
    if clients.empty:
        st.warning("No client data yet — run the ETL first.")
    else:
        a, b = st.columns(2)
        vend = (clients.groupby("vendor", as_index=False)
                [["unique_clients", "total_usage_kb"]].sum()
                .sort_values("unique_clients", ascending=False).head(10))
        with a:
            st.plotly_chart(px.bar(vend, x="unique_clients", y="vendor",
                                   orientation="h",
                                   title="Top client vendors (unique devices)"),
                            use_container_width=True)
        with b:
            wt = (clients.dropna(subset=["wireless_type"])
                  .groupby("wireless_type", as_index=False)["unique_clients"].sum())
            st.plotly_chart(px.pie(wt, names="wireless_type", values="unique_clients",
                                   title="Wi-Fi generation mix", hole=.4),
                            use_container_width=True)

        top = (clients.sort_values("vendor_volume_rank")
               .groupby(["network_name", "vendor_volume_rank"]).head(5))
        st.plotly_chart(px.bar(top, x="total_usage_kb", y="vendor",
                               color="network_name", barmode="group",
                               title="Top talkers per network (KB)"),
                        use_container_width=True)

# --------------------------------------------------------------- map tab
with tab4:
    if devices.empty:
        st.warning("No geolocated devices.")
    else:
        fig = px.scatter_map(
            devices, lat="lat", lon="lng", color="status",
            color_discrete_map=STATUS_COLORS, hover_name="name",
            hover_data=["model", "address", "network_id"],
            zoom=6, center=dict(lat=float(devices["lat"].mean()),
                                lon=float(devices["lng"].mean())),
            title="Device fleet map")
        fig.update_layout(height=560, margin=dict(l=0, r=0, t=40, b=0))
        st.plotly_chart(fig, use_container_width=True)

# ------------------------------------------------------------- alerts tab
with tab5:
    if alerts.empty:
        st.success("No alerts in the last 30 days 🎉")
    else:
        lv = alerts.groupby([alerts["ts"].dt.date, "level"], as_index=False).size()
        st.plotly_chart(px.bar(lv, x="ts", y="size", color="level",
                               color_discrete_map={"critical": "#d62728",
                                                   "warning": "#ff7f0e",
                                                   "info": "#1f77b4"},
                               title="Alert volume"),
                        use_container_width=True)
        st.dataframe(alerts, use_container_width=True, hide_index=True)

st.caption("Meraki Business Analysis · Streamlit · SQLAlchemy 2.0 Core · "
           "PostgreSQL 16 (window functions + materialized views) · "
           "Pandas ETL · Psycopg 3 COPY · Plotly · Docker Compose")
