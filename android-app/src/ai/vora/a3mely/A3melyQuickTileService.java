package ai.vora.a3mely;

import android.app.PendingIntent;
import android.content.Intent;
import android.os.Build;
import android.service.quicksettings.Tile;
import android.service.quicksettings.TileService;

/**
 * Android Quick Settings Tile (Notification Shade shortcut).
 * One tap from any screen launches A3MELY Quick Voice Command without opening Telegram.
 */
public class A3melyQuickTileService extends TileService {
    @Override
    public void onStartListening() {
        super.onStartListening();
        Tile tile = getQsTile();
        if (tile != null) {
            String token = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE).getString("device_token", "");
            tile.setLabel("A3MELY | اعملي");
            tile.setState(token.isEmpty() ? Tile.STATE_INACTIVE : Tile.STATE_ACTIVE);
            tile.updateTile();
        }
    }

    @Override
    public void onClick() {
        super.onClick();
        Intent voiceIntent = new Intent(this, VoiceCommandActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        if (Build.VERSION.SDK_INT >= 34) {
            PendingIntent pi = PendingIntent.getActivity(
                    this, 3001, voiceIntent, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            startActivityAndCollapse(pi);
        } else {
            startActivityAndCollapse(voiceIntent);
        }
    }
}
