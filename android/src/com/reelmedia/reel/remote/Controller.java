package com.reelmedia.reel.remote;

/** One TV's control protocol. Called on the remote's single worker thread, except disconnect. */
interface Controller {
    /**
     * Make sure the TV answers (and, where the protocol keeps one, open its connection).
     * Returns a notice to show even though buttons may work, or null.
     */
    String connect() throws TvException;

    boolean connected();

    boolean supports(Key key);

    void press(Key key) throws TvException;

    void text(String text) throws TvException;

    void backspace() throws TvException;

    void enter() throws TvException;

    /** Opens a streaming app on the TV. Returns what happened, for the status line. */
    String launch(App app) throws TvException;

    /** Off when on, on (or a wake-up attempt) when off. Returns what happened, for the status line. */
    String power() throws TvException;

    /** Keep an open connection from going idle. */
    void keepAlive();

    /** Close any connection; safe from any thread and aborts a wait for the TV. */
    void disconnect();

    /** Hooks for what a controller learns about its TV. */
    interface Events {
        /** The LG is showing its "allow this device" question. */
        void waitingForAllow(Tv tv);

        /** Something worth saving changed: a key, a name, a hardware address. */
        void tvChanged(Tv tv);

        /** Long work under way, such as waking a TV: what to show meanwhile. */
        default void working(Tv tv, String message) {}
    }
}
