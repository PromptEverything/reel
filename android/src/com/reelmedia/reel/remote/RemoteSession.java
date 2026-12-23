package com.reelmedia.reel.remote;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * The phone remote's state: the TVs it knows, the one it controls, and what is happening.
 * Everything that touches a TV runs in order on one worker thread, so buttons arrive in the order
 * they were pressed. Methods may be called from any thread; the listener is called on the worker.
 */
public final class RemoteSession {
    public enum State { NO_TV, CONNECTING, READY, WAITING_FOR_ALLOW, NEEDS_SETTING, UNREACHABLE, FAILED }

    /** What the screen shows. */
    public static final class Snapshot {
        public final List<Tv> tvs;
        public final Tv selected;
        public final State state;
        public final String message;
        public final boolean searching;

        Snapshot(List<Tv> tvs, Tv selected, State state, String message, boolean searching) {
            this.tvs = tvs;
            this.selected = selected;
            this.state = state;
            this.message = message;
            this.searching = searching;
        }
    }

    public interface Listener {
        void changed(Snapshot snapshot);

        /** The TV list (as JSON) and the chosen TV's id, to keep on the phone. */
        void save(String tvs, String selected);
    }

    static final int MAX_PENDING = 8;
    static final String ALLOW = "Look at the LG TV: it is asking whether to allow this phone. Choose Allow with the TV's own "
            + "remote. It asks only once.";
    private final RemoteNet net;
    private final Listener listener;
    private final ScheduledExecutorService worker;
    private final List<Tv> tvs = new ArrayList<Tv>();
    private final AtomicInteger pending = new AtomicInteger(), generation = new AtomicInteger();
    private String selectedId;
    private Controller controller;
    private volatile Controller current;
    private State state = State.NO_TV;
    private String message = "";
    private volatile boolean searching;
    private long lastQuietSearch;
    /** Test hook: control ports for TVs added by address or found by search. 0 is standard. */
    volatile int rokuPort, lgSecurePort, lgPlainPort;
    /** Test hook: how long a search listens. */
    volatile int searchMillis = 3000;
    /** Test hook: where searches are sent. */
    volatile java.net.InetSocketAddress searchTarget = Discovery.SSDP;
    /** Test hook: how long the power button keeps waking an LG. */
    volatile int lgWakeMillis = 30000;
    /** A power press is waiting or under way. */
    private final java.util.concurrent.atomic.AtomicBoolean powerQueued = new java.util.concurrent.atomic.AtomicBoolean();

    private final Controller.Events events = new Controller.Events() {
        @Override public void waitingForAllow(Tv tv) { setState(State.WAITING_FOR_ALLOW, ALLOW); }

        @Override public void tvChanged(Tv tv) { save(); publish(); }

        @Override public void working(Tv tv, String message) { setState(State.CONNECTING, message); }
    };

    public RemoteSession(RemoteNet net, Listener listener, String savedTvs, String savedSelected) {
        this.net = net;
        this.listener = listener;
        worker = Executors.newSingleThreadScheduledExecutor(new ThreadFactory() {
            @Override public Thread newThread(Runnable task) {
                Thread thread = new Thread(task, "reel-remote");
                thread.setDaemon(true);
                return thread;
            }
        });
        tvs.addAll(Tv.listFromJson(savedTvs));
        selectedId = find(savedSelected) != null ? savedSelected : tvs.isEmpty() ? null : preferred().id;
        worker.scheduleWithFixedDelay(new Runnable() {
            @Override public void run() {
                if (controller != null && controller.connected()) controller.keepAlive();
            }
        }, 20, 20, TimeUnit.SECONDS);
    }

    private void onWorker(Runnable task) {
        try { worker.execute(task); } catch (RejectedExecutionException closed) { /* Shut down. */ }
    }

    // ------------------------------------------------------------------ for the screen

    /** The remote is on screen: find TVs the first time, else reach the chosen one. */
    public void open() {
        onWorker(new Runnable() {
            @Override public void run() {
                if (tvs.isEmpty()) { setState(State.NO_TV, "Looking for TVs on this Wi-Fi…"); search(); }
                else { makeController(); connectSelected(); }
            }
        });
    }

    /** The remote is off screen or the app is in the background: let go of the TV. */
    public void close() {
        abortCurrent();
        onWorker(new Runnable() {
            @Override public void run() { if (controller != null) controller.disconnect(); }
        });
    }

    public void shutdown() {
        abortCurrent();
        worker.shutdownNow();
    }

    public void select(final String id) {
        abortCurrent();
        onWorker(new Runnable() {
            @Override public void run() {
                if (find(id) == null) return;
                selectedId = id;
                save();
                makeController();
                connectSelected();
            }
        });
    }

    public void forget(final String id) {
        if (id != null && id.equals(selectedId)) abortCurrent();
        onWorker(new Runnable() {
            @Override public void run() {
                Tv tv = find(id);
                if (tv == null) return;
                tvs.remove(tv);
                if (id.equals(selectedId)) {
                    if (controller != null) controller.disconnect();
                    controller = null;
                    current = null;
                    selectedId = tvs.isEmpty() ? null : preferred().id;
                    save();
                    makeController();
                    connectSelected();
                } else {
                    save();
                    publish();
                }
            }
        });
    }

    public void press(final Key key) {
        if (key != Key.POWER) {
            queue(new Action() {
                @Override public String act(Controller c) throws TvException { c.press(key); return null; }
            });
            return;
        }
        // One power press at a time: waking a TV takes seconds, and a second press queued meanwhile would
        // turn it straight back off once it came on.
        if (!powerQueued.compareAndSet(false, true)) return;
        queue(new Action() {
            @Override public String act(Controller c) throws TvException { return c.power(); }
        }, new Runnable() {
            @Override public void run() { powerQueued.set(false); }
        });
    }

    public void text(final String text) {
        if (text == null || text.isEmpty()) return;
        queue(new Action() {
            @Override public String act(Controller c) throws TvException { c.text(text); return null; }
        });
    }

    public void backspace() {
        queue(new Action() {
            @Override public String act(Controller c) throws TvException { c.backspace(); return null; }
        });
    }

    public void enter() {
        queue(new Action() {
            @Override public String act(Controller c) throws TvException { c.enter(); return null; }
        });
    }

    /** Opens a streaming app (Netflix, YouTube, ...) on the chosen TV. */
    public void launch(final App app) {
        if (app == null) return;
        queue(new Action() {
            @Override public String act(Controller c) throws TvException { return c.launch(app); }
        });
    }

    /** Looks for TVs on the Wi-Fi; new ones are added and moved ones get their new address. */
    public void search() {
        if (searching) return;
        searching = true;
        publishLater();
        final int ms = searchMillis;
        final java.net.InetSocketAddress target = searchTarget;
        background(new Runnable() {
            @Override public void run() {
                final List<Tv> found = Discovery.describe(net, Discovery.listen(net, target, ms));
                onWorker(new Runnable() {
                    @Override public void run() {
                        searching = false;
                        merge(found, true);
                    }
                });
            }
        });
    }

    /** Adds whatever TV answers at an address typed in by hand. */
    public void add(final String typed) {
        setStateLater(State.CONNECTING, "Checking " + typed.trim() + "…");
        final int roku = rokuPort, secure = lgSecurePort, plain = lgPlainPort;
        background(new Runnable() {
            @Override public void run() {
                try {
                    final List<Tv> found = Discovery.at(net, typed, roku, secure, plain);
                    abortCurrent();  // A TV still being reached (or an LG waiting on Allow) gives way to the one just added.
                    onWorker(new Runnable() {
                        @Override public void run() {
                            String first = merge(found, false);
                            if (first != null) selectedId = first;
                            save();
                            makeController();
                            connectSelected();
                        }
                    });
                } catch (final TvException error) {
                    onWorker(new Runnable() {
                        @Override public void run() { setState(State.FAILED, error.getMessage()); }
                    });
                }
            }
        });
    }

    // ------------------------------------------------------------------ on the worker

    private interface Action {
        /** Returns a status message to show, or null for the usual "ready" line. */
        String act(Controller c) throws TvException;
    }

    private void queue(final Action action) {
        queue(action, null);
    }

    /** Runs the action on the worker; afterwards (also when it is dropped) runs after, if given. */
    private void queue(final Action action, final Runnable after) {
        if (pending.incrementAndGet() > MAX_PENDING) {
            pending.decrementAndGet();  // The TV is not keeping up; drop rather than replay a backlog later.
            if (after != null) after.run();
            return;
        }
        final int ticket = generation.get();
        try {
            worker.execute(new Runnable() {
                @Override public void run() {
                    try {
                        pending.decrementAndGet();
                        Tv tv = find(selectedId);
                        if (ticket != generation.get() || tv == null) return;
                        if (controller == null) makeController();
                        if (!controller.connected()) setState(State.CONNECTING, "Connecting to " + tv.name + "…");
                        try {
                            String result = action.act(controller);
                            if (ticket != generation.get()) return;
                            if (result != null) setState(State.READY, result);
                            else if (state != State.READY) setState(State.READY, ready(tv));
                        } catch (TvException error) {
                            if (ticket == generation.get()) fail(tv, error);
                        }
                    } finally {
                        if (after != null) after.run();
                    }
                }
            });
        } catch (RejectedExecutionException closed) {
            pending.decrementAndGet();
            if (after != null) after.run();
        }
    }

    private void applyTestPorts(Tv tv) {
        if (rokuPort > 0) tv.port = rokuPort;
        if (lgSecurePort > 0) tv.securePort = lgSecurePort;
        if (lgPlainPort > 0) tv.plainPort = lgPlainPort;
    }

    private void makeController() {
        Tv tv = find(selectedId);
        if (tv != null) applyTestPorts(tv);
        if (controller != null) controller.disconnect();
        if (tv == null) controller = null;
        else if (tv.isRoku()) controller = new RokuController(tv, net, events);
        else {
            LgController lg = new LgController(tv, net, events);
            lg.searchTarget = searchTarget;
            lg.wakeMillis = lgWakeMillis;
            controller = lg;
        }
        current = controller;
    }

    private void connectSelected() {
        Tv tv = find(selectedId);
        if (tv == null) {
            setState(State.NO_TV, searching ? "Looking for TVs on this Wi-Fi…" : "No TVs yet. Tap Find TVs while this phone is "
                    + "on the home Wi-Fi, or add a TV by its address.");
            return;
        }
        if (controller == null) makeController();
        final int ticket = generation.get();
        setState(State.CONNECTING, "Connecting to " + tv.name + "…");
        try {
            String notice = controller.connect();
            if (ticket != generation.get()) return;
            if (notice != null) setState(State.NEEDS_SETTING, notice);
            else setState(State.READY, ready(tv));
        } catch (TvException error) {
            if (ticket == generation.get()) fail(tv, error);
        }
    }

    private static String ready(Tv tv) { return "Ready: " + tv.name + " (" + tv.address + ")"; }

    private void fail(Tv tv, TvException error) {
        switch (error.kind) {
            case ROKU_LIMITED: setState(State.NEEDS_SETTING, error.getMessage()); break;
            case UNREACHABLE:
                setState(State.UNREACHABLE, error.getMessage());
                quietSearch();
                break;
            default:
                if ("Stopped.".equals(error.getMessage())) return;
                setState(State.FAILED, error.getMessage());
        }
    }

    /** A TV that stopped answering may have a new address from the router: look, at most once a minute. */
    private void quietSearch() {
        long now = System.currentTimeMillis();
        if (searching || now - lastQuietSearch < 60000) return;
        lastQuietSearch = now;
        search();
    }

    /**
     * Adds or updates found TVs; returns the id of the first one. After a search it also reconnects when
     * the chosen TV moved and says what the search found; add() connects to what it found itself.
     */
    private String merge(List<Tv> found, boolean fromSearch) {
        Tv chosen = find(selectedId);
        String chosenAddress = chosen == null ? null : chosen.address;
        String first = null;
        int added = 0;
        for (Tv tv : found) {
            applyTestPorts(tv);
            Tv known = match(tv);
            if (known == null) {
                tvs.add(tv);
                added++;
                known = tv;
            } else {
                // A TV first added by address takes its permanent identity once a search hears from it.
                if (!byAddress(tv) && !tv.id.equals(known.id)) {
                    if (known.id.equals(selectedId)) selectedId = tv.id;
                    known.id = tv.id;
                }
                known.address = tv.address;
                if (!Tv.defaultName(tv.kind).equals(tv.name)) known.name = tv.name;
                if (tv.model != null) known.model = tv.model;
                for (String mac : tv.macs()) known.addMac(mac);
                known.port = tv.port;
                known.securePort = tv.securePort;
                known.plainPort = tv.plainPort;
            }
            if (first == null) first = known.id;
        }
        boolean moved = chosen != null && chosenAddress != null && !chosenAddress.equals(chosen.address);
        boolean noneChosen = find(selectedId) == null;
        if (noneChosen && !tvs.isEmpty()) selectedId = preferred().id;
        save();
        if (!fromSearch) return first;
        Tv now = find(selectedId);
        if (noneChosen || moved) {
            makeController();
            connectSelected();
        } else if (found.isEmpty()) {
            // A TV that is working stays shown as ready: the search may simply be blocked (multicast off on the router).
            if (state == State.READY && now != null) setState(State.READY, ready(now) + ". No other TVs answered the search.");
            else if (state == State.NO_TV || state == State.CONNECTING)
                setState(state, "No TVs answered. Check that this phone is on the home Wi-Fi and the TVs are plugged in, "
                        + "or add a TV by its address.");
            else publish();  // What went wrong with the chosen TV stays in view: it says more than an empty search.
        } else if (added > 0) setState(state, "Found " + added + " new TV" + (added == 1 ? "" : "s") + ".");
        else publish();
        return first;
    }

    /** First choice: a TV that answers without asking anything on screen (a Roku, or an LG that already allowed this phone). */
    private Tv preferred() {
        for (Tv tv : tvs) if (tv.isRoku() || tv.key != null) return tv;
        return tvs.get(0);
    }

    /** Same identity; or same kind and address when either was only ever known by its address. */
    private Tv match(Tv tv) {
        for (Tv known : tvs) if (known.id.equals(tv.id)) return known;
        for (Tv known : tvs)
            if (known.kind.equals(tv.kind) && known.address.equals(tv.address) && (byAddress(known) || byAddress(tv))) return known;
        return null;
    }

    private static boolean byAddress(Tv tv) { return tv.id.equals(tv.kind + ":" + tv.address); }

    private Tv find(String id) {
        if (id == null) return null;
        for (Tv tv : tvs) if (tv.id.equals(id)) return tv;
        return null;
    }

    private void abortCurrent() {
        generation.incrementAndGet();
        Controller c = current;
        if (c != null) c.disconnect();
    }

    private void setState(State next, String text) {
        state = next;
        message = text == null ? "" : text;
        publish();
    }

    private void setStateLater(final State next, final String text) {
        onWorker(new Runnable() {
            @Override public void run() { setState(next, text); }
        });
    }

    private void publishLater() {
        onWorker(new Runnable() {
            @Override public void run() { publish(); }
        });
    }

    private void publish() {
        listener.changed(new Snapshot(Collections.unmodifiableList(new ArrayList<Tv>(tvs)), find(selectedId), state, message, searching));
    }

    private void save() {
        listener.save(Tv.listToJson(tvs), selectedId);
    }

    private static void background(Runnable task) {
        Thread thread = new Thread(task, "reel-remote-search");
        thread.setDaemon(true);
        thread.start();
    }
}
