-- =========================================================================
-- Required Demo Query: Tomorrow's Final Schedule Listed by Technician
-- Replace :service_date with CURRENT_DATE + 1 (or your simulated SERVICE_DATE)
-- =========================================================================

SELECT
    fs.service_date,
    t.technician_id,
    t.name            AS technician_name,
    t.zone,
    fs.time_slot,
    fs.entry_type,
    COALESCE(fs.visit_id, fs.waitlist_id) AS booking_ref,
    c.name            AS customer_name,
    c.phone           AS customer_phone,
    fs.appliance_type,
    fs.decision_reason
FROM final_schedule fs
JOIN technicians t ON t.technician_id = fs.technician_id
JOIN customers   c ON c.customer_id   = fs.customer_id
WHERE fs.service_date = CURRENT_DATE + INTERVAL '1 day'
ORDER BY t.technician_id ASC, fs.time_slot ASC;

-- =========================================================================
-- Bonus Diagnostic Query 1: Open / Unbooked Technician Slots Tomorrow
-- =========================================================================
WITH slots(time_slot) AS (
    VALUES ('09:00-11:00'), ('11:00-13:00'), ('14:00-16:00'), ('16:00-18:00')
)
SELECT
    t.technician_id,
    t.name AS technician_name,
    s.time_slot
FROM technicians t
CROSS JOIN slots s
LEFT JOIN final_schedule fs
    ON fs.technician_id = t.technician_id
   AND fs.time_slot = s.time_slot
   AND fs.service_date = CURRENT_DATE + INTERVAL '1 day'
WHERE t.active = TRUE
  AND fs.schedule_id IS NULL
ORDER BY s.time_slot, t.technician_id;

-- =========================================================================
-- Bonus Diagnostic Query 2: Proof That Double Booking Fails
-- Attempting to insert a duplicate (service_date, technician_id, time_slot)
-- raises SQLSTATE 23505 (unique_violation) on constraint uq_final_schedule_tech_slot.
-- =========================================================================
-- INSERT INTO final_schedule (
--     service_date, technician_id, time_slot, visit_id, customer_id,
--     appliance_type, entry_type, decision_reason
-- ) VALUES (
--     CURRENT_DATE + INTERVAL '1 day', 'TECH-01', '09:00-11:00', 'VIS-999',
--     'CUST-001', 'AC', 'confirmed', 'Intentional duplicate test — MUST FAIL'
-- );
