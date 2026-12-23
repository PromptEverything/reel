package com.reelmedia.reel.remote;

/** A button on the phone's remote, named for what it does rather than for one TV's protocol. */
public enum Key {
    UP("Up", "UP", true),
    DOWN("Down", "DOWN", true),
    LEFT("Left", "LEFT", true),
    RIGHT("Right", "RIGHT", true),
    OK("Select", "ENTER", false),
    BACK("Back", "BACK", false),
    HOME("Home", "HOME", false),
    /** Roku: the star (options) button. LG: the settings (gear) button. */
    MENU("Info", "MENU", false),
    /** Roku only: its Play key toggles play and pause. */
    PLAY_PAUSE("Play", null, false),
    /** LG only: separate keys, as on its own remote. */
    PLAY(null, "PLAY", false),
    PAUSE(null, "PAUSE", false),
    REWIND("Rev", "REWIND", true),
    FAST_FORWARD("Fwd", "FASTFORWARD", true),
    VOLUME_UP("VolumeUp", "VOLUMEUP", true),
    VOLUME_DOWN("VolumeDown", "VOLUMEDOWN", true),
    MUTE("VolumeMute", "MUTE", false),
    /** Handled per TV: off when on, wake when off. */
    POWER(null, null, false);

    /** Roku External Control Protocol key name, or null when a Roku has no such key. */
    public final String roku;
    /** LG webOS input-socket button name, or null when the LG has no such button. */
    public final String lg;
    /** Holding the phone button repeats it, like holding the TV's own remote. */
    public final boolean repeats;

    Key(String roku, String lg, boolean repeats) {
        this.roku = roku;
        this.lg = lg;
        this.repeats = repeats;
    }
}
