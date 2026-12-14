USE hosipital_records;
SELECT * FROM patients;
SELECT* FROM encounters;


##List Patient Encounter
SELECT p.FIRST,p.LAST,e.ENCOUNTERCLASS FROM patients p
INNER JOIN encounters e ON p.Id=e.PATIENT;

##Emergency Encounters
SELECT p.FIRST,p.LAST,e.ENCOUNTERCLASS FROM patients p
INNER JOIN encounters e ON p.Id=e.PATIENT 
WHERE ENCOUNTERCLASS="emergency";

##Expensive Encounters

SELECT p.FIRST,p.LAST,e.TOTAL_CLAIM_COST FROM patients P
INNER JOIN encounters e ON p.Id =e.PATIENT
WHERE e.TOTAL_CLAIM_COST>500 
ORDER BY e.TOTAL_CLAIM_COST DESC;

SELECT COUNT(*) AS Total_Expensive_Encounters
FROM encounters
WHERE TOTAL_CLAIM_COST > 500;


