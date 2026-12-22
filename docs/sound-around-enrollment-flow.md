# Sound Around enrollment security workflow

The existing signed Sound Around EXE can still be used. IT approves each new device for a short period before installation. A copy of the reusable installer alone cannot register an arbitrary device. Existing endpoints continue to authenticate with their own credentials and keep their assigned license seats.

```mermaid
flowchart TD
    A[IT verifies the new device and approves its MAC for the current batch] --> B[IT runs the existing signed Sound Around EXE]
    B --> C{Trusted installer and valid batch?}
    C -- No --> M[Reject enrollment]
    C -- Yes --> D{Approved device already enrolled?}
    D -- Yes --> E{Existing device credential matches?}
    E -- No --> M
    E -- Yes --> I[Keep existing enrollment and license seat]
    D -- No --> F{Device approval is current and capacity is available?}
    F -- No --> M
    F -- Yes --> G[Bind the device token and consume the approval in one transaction]
    G --> H[Device reports using its own token and assigned seat]
    I --> H
    J[IT revokes a leaked batch] --> K[Block future enrollments through that installer]
    K --> L[Previously enrolled devices continue reporting]
```

## IT procedure

1. Confirm the asset and its active network adapter MAC through your existing IT inventory or directly on the PC.
2. Approve that MAC on the batch used by the signed installer. The default approval period is 30 minutes. Use the actual batch ID and MAC in place of these examples.

   ```shell
   python manage.py windows_deployment_grant approve-device --batch-id 123 --mac 02:11:22:33:44:55 --minutes 30
   ```

3. Run the existing EXE during the approval window. Check that the endpoint appears once with one license seat.
4. If an installer is lost or shared outside IT, use the existing `revoke-batch` command. An unused device approval can also be revoked using `revoke` and the approval ID printed by `approve-device`.

Approval matches the MAC reported by the installer. A MAC can be spoofed, so this is an IT authorization check rather than hardware attestation. Keep installer distribution private and use short approval windows. The existing WatchGuard access policy remains in place for the single-company server.
