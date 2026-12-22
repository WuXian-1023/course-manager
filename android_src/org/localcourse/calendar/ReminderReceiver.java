package org.localcourse.calendar;

import android.app.*;
import android.content.*;
import android.os.Build;
import org.json.*;
import java.text.SimpleDateFormat;
import java.util.Locale;

/** One inexact wakeup for the next batch. The queue contains no descriptions. */
public class ReminderReceiver extends BroadcastReceiver {
    private static final String CHANNEL = "calendar_v1";
    private static final String WAKE = "org.localcourse.calendar.WAKE";

    public static boolean enabled(Context c) {
        NotificationManager n = c.getSystemService(NotificationManager.class);
        if (Build.VERSION.SDK_INT >= 26) {
            n.createNotificationChannel(new NotificationChannel(CHANNEL, "日程提醒",
                    NotificationManager.IMPORTANCE_DEFAULT));
            if (n.getNotificationChannel(CHANNEL).getImportance() == 0) return false;
        }
        return n.areNotificationsEnabled();
    }

    public static synchronized void update(Context c, String payload) throws JSONException {
        SharedPreferences prefs = c.getSharedPreferences(CHANNEL, Context.MODE_PRIVATE);
        JSONArray items = new JSONArray(payload == null ? prefs.getString("queue", "[]") : payload);
        JSONArray pending = new JSONArray();
        JSONObject sent = new JSONObject(prefs.getString("sent", "{}"));
        long now = System.currentTimeMillis(), next = Long.MAX_VALUE;
        SimpleDateFormat fmt = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm", Locale.US);
        for (java.util.Iterator<String> it = sent.keys(); it.hasNext();) {
            if (sent.optLong(it.next()) < now - 86400000L) it.remove();
        }
        for (int i = 0; i < items.length(); i++) {
            JSONObject item = items.getJSONObject(i);
            long due;
            try { due = fmt.parse(item.getString("due")).getTime(); }
            catch (java.text.ParseException ex) { continue; }
            String key = item.getString("key");
            if (sent.has(key) || due < now - 3600000L) continue;
            if (due > now) {
                pending.put(item);
                next = Math.min(next, due);
            } else if (enabled(c)) {
                Notification.Builder b = Build.VERSION.SDK_INT >= 26
                    ? new Notification.Builder(c, CHANNEL) : new Notification.Builder(c);
                Intent launch = c.getPackageManager().getLaunchIntentForPackage(c.getPackageName());
                if (launch != null) {
                    launch.putExtra("calendar_day", item.getString("start").substring(0, 10));
                    b.setContentIntent(PendingIntent.getActivity(c, key.hashCode(), launch,
                            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE));
                }
                b.setSmallIcon(android.R.drawable.ic_dialog_info).setAutoCancel(true)
                 .setVisibility(Notification.VISIBILITY_PRIVATE)
                 .setContentTitle(item.getString("title"))
                 .setContentText(item.getString("start").replace('T', ' '));
                c.getSystemService(NotificationManager.class).notify(key, 1, b.build());
                sent.put(key, now);
            }
        }
        prefs.edit().putString("queue", pending.toString()).putString("sent", sent.toString()).commit();
        AlarmManager alarms = c.getSystemService(AlarmManager.class);
        PendingIntent token = PendingIntent.getBroadcast(c, 0,
                new Intent(c, ReminderReceiver.class).setAction(WAKE), PendingIntent.FLAG_IMMUTABLE);
        if (next == Long.MAX_VALUE) alarms.cancel(token);
        else alarms.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, next, token);
    }

    @Override public void onReceive(Context c, Intent intent) {
        try { update(c, null); }
        catch (Exception e) { android.util.Log.w("Calendar", "Reminder scheduling failed"); }
    }
}
