age<-15


if(age>=18){
  print("You are an adult")
} else{
  print("You are a minor")
}

score<-75
if(score>=90){
  print("Grade:A")
}else if(score>=80){
  print("Grade:B")
}else if(score>=70){
  print("Grade:C")
}else {
  print("Grade:F")
}

age<-c(15,22,17,30,12)
ifelse(age>=18,"Adult","Minor")