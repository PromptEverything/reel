# Android offline playback checks

Run with a disposable Android profile, a test-signed build and a temporary Reel library containing generated clips. Use a fresh server database for each run. The progress tests deliberately change the server position.

| Exercise | Expected result |
| --- | --- |
| Prepare a download with a conversion failure dated three minutes ago (422). Poll again, then tap the title. | Delayed polls leave the encoder idle. Tapping the row sends one explicit retry. The new 720p copy reaches Ready. |
| Refuse the first explicit retry with 429 or 503. | The row stays at Retry queued and the next scheduled attempt can restart conversion without a second tap. |
| Tap a failed copy with a long delay left on an idle job, then repeat while another copy is transferring. | An idle delay is replaced. An active transfer finishes before the requested retry starts. |
| Return a temporary 503 during preparation or cut the media response short. | The transfer pauses and can retry without a tap. |
| Stop the job during a media read, then reschedule. | The row shows “waiting to resume” until the worker can finish. |
| Sync an older offline play against a more recent server play. Play it locally again and sync. | The server position and watched flag win first. The next local change clears the notice. An earlier response cannot clear a newer pending play. |
| Sync an older position while a copy is still queued, then finish downloading. | The server position wins and the notice remains visible when the copy becomes Ready. |
| Remove a watched copy with pending progress. | The file disappears. The removed row keeps the pending progress until it reaches the server. |
| Open Review watched with two watched clips and one unwatched clip. Select just the second watched clip and confirm. | Only the selected file and synced row disappear. Reclaimable size drops by that file's size. The original stays in the server library. |

Test physical storage pressure, Doze and metered networks separately.
