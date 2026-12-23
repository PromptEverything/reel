package com.reelmedia.reel.remote;

import java.io.IOException;

/** A TV failure whose message is shown on the remote as is. */
public class TvException extends IOException {
    private static final long serialVersionUID = 1L;
    public enum Kind {
        /** Nothing answered: the TV is off, asleep or away. */
        UNREACHABLE,
        /** The Roku answers but its "Control by mobile apps" setting blocks buttons. */
        ROKU_LIMITED,
        /** The LG was asked to allow this phone and has not (yet). */
        NOT_ALLOWED,
        /** Anything else. */
        FAILED
    }

    public final Kind kind;

    public TvException(Kind kind, String message) {
        super(message);
        this.kind = kind;
    }

    public TvException(Kind kind, String message, Throwable cause) {
        super(message, cause);
        this.kind = kind;
    }
}
